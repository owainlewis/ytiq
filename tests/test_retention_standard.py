import pytest

from ytiq import config, db, queries, retention, sync
from tests.conftest import CHANNEL_ID, iso
from tests.test_mcp import call, error, mcp_db, seed


@pytest.fixture(autouse=True)
def standard(monkeypatch, legacy_approved_mode):
    monkeypatch.setattr(config, "ANALYTICS_APPROVED", False)


def test_no_new_derived_metadata_and_no_shorts_probe(conn, fake, yt, monkeypatch):
    fake.add_channel()
    fake.add_video("fresh000001", 1000, 1, duration="PT30S", short=True)
    monkeypatch.setattr(yt, "is_short", lambda *_: pytest.fail("unofficial Shorts probe"))
    sync.add_channel(conn, yt, "@test")
    assert conn.execute("SELECT COUNT(*) FROM video_snapshots").fetchone()[0] == 0
    v = conn.execute("SELECT * FROM videos").fetchone()
    assert v["view_count"] == 1000
    assert v["outlier_score"] is None and v["views_per_day"] is None


def test_http_hides_expired_metadata_and_scores(client, fake):
    fake.add_channel()
    fake.add_video("fresh000001", 1000, 1)
    fake.add_video("stale000001", 1000, 2)
    assert client.post("/api/channels", json={"input": "@test"}).status_code == 201
    with db.connect() as conn:
        conn.execute("UPDATE videos SET fetched_at=?, outlier_score=9, views_per_day=77 WHERE id='stale000001'", (iso(31),))
        conn.execute("UPDATE videos SET outlier_score=8, views_per_day=44 WHERE id='fresh000001'")
    assert client.get("/api/status").json()["analytics_approved"] is False
    rows = client.get("/api/videos").json()
    assert [v["id"] for v in rows] == ["fresh000001"]
    assert rows[0]["outlier_score"] is None and rows[0]["views_per_day"] is None
    assert client.get("/api/videos/stale000001").status_code == 404
    assert client.get("/api/videos?sort=score").status_code == 403
    assert client.get("/api/videos.csv?sort=rising").status_code == 403
    assert "stale000001" not in client.get("/api/videos.csv").text


def test_mcp_pauses_patterns_historical_metrics_and_transcripts(mcp_db):
    seed(mcp_db, CHANNEL_ID, [("fresh", "Fresh", 5, 12), ("stale", "Stale", 8, 15)])
    with mcp_db:
        mcp_db.execute("UPDATE videos SET fetched_at=? WHERE id='fresh'", (iso(1),))
        mcp_db.execute("UPDATE videos SET fetched_at=? WHERE id='stale'", (iso(31),))
    out = call("search_videos")
    assert [v["id"] for v in out["videos"]] == ["fresh"]
    assert out["videos"][0]["outlier_score"] is None
    for name, args in [("find_patterns", {}), ("channel_report", {"channel_id": CHANNEL_ID}),
                       ("search_videos", {"sort": "score"}), ("get_transcript", {"video_id": "fresh"})]:
        assert "approval" in error(name, **args) or name == "get_transcript"


def test_dry_run_and_fixture_scrub_keep_author_notes(tmp_path):
    path = tmp_path / "fixture.db"
    conn = db.connect(path)
    db.init(conn)
    seed(conn, CHANNEL_ID, [("stale", "Expired title", 9, 50), ("fresh", "Current title", 4, 5)])
    with conn:
        conn.execute("UPDATE channels SET refreshed_at=?, thumbnail_url='https://example.test/stale'", (iso(31),))
        conn.execute("UPDATE videos SET fetched_at=? WHERE id='fresh'", (iso(1),))
        conn.execute("UPDATE videos SET fetched_at=?, description='Expired description' WHERE id='stale'", (iso(31),))
        conn.execute("INSERT INTO boards(id,name) VALUES (1,'Editorial')")
        conn.execute("INSERT INTO board_items(board_id,video_id,note) VALUES (1,'stale','My original note')")
        conn.execute("INSERT INTO video_snapshots(video_id,taken_at,view_count) VALUES ('fresh',?,123)", (iso(1),))
    assert retention.run(path)["counts"]["snapshots"] == 1
    assert conn.execute("SELECT title FROM videos WHERE id='stale'").fetchone()[0] == "Expired title"
    board = queries.board_items(conn, 1)[0]
    assert board["note"] == "My original note" and board["title"] == "Refresh required"
    assert board["thumbnail_url"] is None and board["metadata_expired"]
    assert queries.video_detail(conn, "stale")["description"] == ""
    assert queries.board_list(conn)[0]["covers"] == []
    assert retention.run(path, apply=True)["applied"]
    assert conn.execute("SELECT COUNT(*) FROM video_snapshots").fetchone()[0] == 0
    assert conn.execute("SELECT outlier_score FROM videos WHERE id='fresh'").fetchone()[0] is None
    assert conn.execute("SELECT description FROM videos WHERE id='stale'").fetchone()[0] is None
    assert conn.execute("SELECT note FROM board_items").fetchone()[0] == "My original note"
    assert conn.execute("SELECT title FROM videos WHERE id='fresh'").fetchone()[0] == "Current title"
    conn.close()


def test_saving_board_reference_only_fetches_selected_video(conn, fake, yt):
    fake.add_channel()
    fake.add_video("saved000001", 1000, 1)
    fake.add_video("other000001", 1000, 2)
    sync.save_video(conn, yt, "https://www.youtube.com/watch?v=saved000001")
    assert conn.execute("SELECT COUNT(*) FROM videos").fetchone()[0] == 1
    assert "playlistItems" not in fake.calls


def test_periodic_expiry_and_restart_preserve_notes_and_remove_external_cache(tmp_path, monkeypatch):
    import asyncio
    import os
    import time

    from fastapi.testclient import TestClient
    from ytiq import app as app_module

    path = tmp_path / "maintenance.db"
    monkeypatch.setattr(config, "DB_PATH", path)
    monkeypatch.setattr(retention, "INTERVAL_SECONDS", 0.01)
    conn = db.connect(path)
    db.init(conn)
    saved_channel = CHANNEL_ID
    unsaved_channel = "UC" + "b" * 22
    seed(conn, saved_channel, [("saved", "Saved title", 8, 50), ("old", "Old unsaved", 9, 50)])
    seed(conn, unsaved_channel, [("orphan", "Untracked old title", 3, 50)], tracked=False)
    with conn:
        conn.execute("UPDATE channels SET refreshed_at=?", (iso(28),))
        conn.execute("UPDATE videos SET fetched_at=?", (iso(28),))
        conn.execute("INSERT INTO boards(id,name) VALUES (1,'Editorial')")
        conn.execute("INSERT INTO board_items(board_id,video_id,note) VALUES (1,'saved','Original note')")
        conn.execute("INSERT INTO video_transcripts(video_id,content,fetched_at) VALUES ('saved','External transcript',?)", (iso(1),))
        conn.execute("INSERT INTO video_snapshots(video_id,taken_at,view_count) VALUES ('saved',?,333)", (iso(1),))
    config.AVATAR_DIR.mkdir()
    avatar = config.AVATAR_DIR / f"{saved_channel}.jpg"
    avatar.write_bytes(b"cached image")
    unrelated = config.AVATAR_DIR / "keep-my-own-art.jpg"
    unrelated.write_bytes(b"user file")
    retention.maintain()
    assert conn.execute("SELECT title FROM videos WHERE id='saved'").fetchone()[0] == "Saved title"
    assert conn.execute("SELECT COUNT(*) FROM video_transcripts").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM video_snapshots").fetchone()[0] == 0
    assert avatar.exists()

    # The same source rows age past the cutoff in the next scheduled maintenance run.
    with conn:
        conn.execute("UPDATE channels SET refreshed_at=?", (iso(retention.EXPIRY_DAYS),))
        conn.execute("UPDATE videos SET fetched_at=?", (iso(retention.EXPIRY_DAYS),))
    old = time.time() - (retention.EXPIRY_DAYS + 0.1) * 86400
    os.utime(avatar, (old, old))

    async def exercise_periodic():
        stop = asyncio.Event()
        task = asyncio.create_task(app_module.maintain_periodically(stop))
        try:
            for _ in range(100):
                if app_module.retention_state["healthy"] and not avatar.exists():
                    break
                await asyncio.sleep(0.01)
        finally:
            stop.set()
            await task

    asyncio.run(exercise_periodic())
    assert app_module.retention_state["healthy"]
    assert not avatar.exists() and unrelated.read_bytes() == b"user file"
    assert conn.execute("SELECT title FROM videos WHERE id='saved'").fetchone()[0] == "Refresh required"
    assert conn.execute("SELECT COUNT(*) FROM videos WHERE id IN ('old','orphan')").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM channels WHERE id=?", (unsaved_channel,)).fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM channels WHERE id=? AND tracked=1", (saved_channel,)).fetchone()[0] == 1
    # Repeated sweeps don't rewrite already-clean editorial placeholders.
    changes = conn.total_changes
    retention.scrub(conn)
    assert conn.total_changes == changes

    # Simulate independently old metadata restored onto disk before restart.
    with conn:
        conn.execute("UPDATE videos SET title='Restored stale source',fetched_at=? WHERE id='saved'", (iso(60),))
    with TestClient(app_module.app):
        assert conn.execute("SELECT title FROM videos WHERE id='saved'").fetchone()[0] == "Refresh required"
        assert conn.execute("SELECT note FROM board_items").fetchone()[0] == "Original note"
    conn.close()


def test_refresh_failure_and_missing_source(conn, fake, yt, monkeypatch):
    from ytiq.youtube import YouTubeError

    fake.add_channel()
    fake.add_video("saved000001", 1000, 1)
    fake.add_video("other000001", 2000, 2)
    sync.add_channel(conn, yt, "@test")
    with conn:
        conn.execute("INSERT INTO boards(id,name) VALUES (1,'Editorial')")
        conn.execute("INSERT INTO board_items(board_id,video_id,note) VALUES (1,'saved000001','Original note')")
        conn.execute("UPDATE channels SET refreshed_at=?", (iso(28),))
        conn.execute("UPDATE videos SET fetched_at=?", (iso(28),))
    before = conn.execute("SELECT refreshed_at FROM channels").fetchone()[0]
    with monkeypatch.context() as m:
        def fail(*_):
            raise YouTubeError("Transient network failure")
        m.setattr(yt, "channels_by_ids", fail)
        with pytest.raises(YouTubeError):
            sync.refresh_channel(conn, yt, CHANNEL_ID)
    assert conn.execute("SELECT refreshed_at FROM channels").fetchone()[0] == before

    # A requested video explicitly missing from a successful videos.list call
    # is different from a network error or an old upload absent from recent IDs.
    fake.videos.pop("saved000001")
    fake.videos.pop("other000001")
    sync.refresh_channel(conn, yt, CHANNEL_ID)
    assert conn.execute("SELECT fetched_at FROM videos WHERE id='saved000001'").fetchone()[0] is None
    assert conn.execute("SELECT COUNT(*) FROM videos WHERE id='other000001'").fetchone()[0] == 0
    assert conn.execute("SELECT note FROM board_items").fetchone()[0] == "Original note"
    fake.channels.clear()
    with pytest.raises(YouTubeError, match="no longer exists"):
        sync.refresh_channel(conn, yt, CHANNEL_ID)
    assert conn.execute("SELECT title FROM channels").fetchone()[0] == "Refresh required"
    assert conn.execute("SELECT note FROM board_items").fetchone()[0] == "Original note"


def test_stale_channel_order_and_status_count(client, fake):
    a, b, c = (("UC" + char * 22) for char in "abc")
    with db.connect() as conn:
        seed(conn, a, [("stale-a", "Old title", 4, 50)], title="ZZZ hidden old title")
        seed(conn, b, [("stale-b", "Old title", 8, 50)], title="AAA hidden old title")
        seed(conn, c, [("fresh-c", "Current title", 2, 1)], title="Current title")
        conn.execute("UPDATE channels SET refreshed_at=? WHERE id IN (?,?)", (iso(31), a, b))
        conn.execute("UPDATE videos SET fetched_at=? WHERE id='fresh-c'", (iso(1),))
        conn.commit()
    rows = client.get("/api/channels").json()
    assert [row["id"] for row in rows] == [c,a,b]  # sorted by returned title, not hidden title
    assert rows[1]["title"] == rows[2]["title"] == "Refresh required"
    assert client.get("/api/status").json()["videos"] == 1
    assert call("status")["counts"]["videos"] == 1
    assert call("status")["counts"]["scored_videos"] is None
