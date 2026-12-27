import pytest

from ytiq import config, db, queries, retention, sync
from tests.conftest import CHANNEL_ID, iso
from tests.test_mcp import call, error, mcp_db, seed


@pytest.fixture(autouse=True)
def standard(monkeypatch, legacy_approved_mode):
    monkeypatch.setattr(config, "ANALYTICS_APPROVED", False)
    monkeypatch.setattr(config, "RETENTION_ENABLED", True)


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


@pytest.mark.parametrize("operation", ["refresh", "save"])
def test_sweep_between_channel_commit_and_video_insert(tmp_path, fake, monkeypatch, operation):
    from contextlib import contextmanager
    from ytiq.youtube import YouTube
    import httpx

    path = tmp_path / f"{operation}.db"
    conn, sweeper = db.connect(path), db.connect(path)
    db.init(conn)
    seed(conn, CHANNEL_ID, [], tracked=False)
    with conn:
        conn.execute("UPDATE channels SET refreshed_at=?", (iso(31),))
    fake.add_channel()
    fake.add_video("saved000001", 1000, 1)
    yt = YouTube(conn, api_key="test", http=httpx.Client(transport=httpx.MockTransport(fake.handler)))
    transaction = sync.transaction
    interleaves = []

    @contextmanager
    def interleave(connection):
        with transaction(connection):
            yield
        # Real second-connection sweep immediately after any channel-only commit,
        # reproducing the exact window where the old code deleted the channel.
        if connection.execute("SELECT COUNT(*) FROM videos").fetchone()[0] == 0:
            interleaves.append(retention.scrub(sweeper))

    monkeypatch.setattr(sync, "transaction", interleave)
    if operation == "refresh":
        assert sync.refresh_channel(conn, yt, CHANNEL_ID) == 1
    else:
        assert sync.save_video(conn, yt, "https://www.youtube.com/watch?v=saved000001") == "saved000001"
    assert interleaves
    assert conn.execute("SELECT title FROM channels WHERE id=?", (CHANNEL_ID,)).fetchone()[0] == "Test Channel"
    assert conn.execute("SELECT COUNT(*) FROM videos WHERE id='saved000001'").fetchone()[0] == 1
    conn.close()
    sweeper.close()


def test_explicit_missing_saved_video_clears_source_not_note(conn, fake, yt):
    from ytiq.youtube import YouTubeError

    fake.add_channel()
    fake.add_video("saved000001", 1000, 1)
    sync.save_video(conn, yt, "https://www.youtube.com/watch?v=saved000001")
    with conn:
        conn.execute("INSERT INTO boards(id,name) VALUES (1,'Editorial')")
        conn.execute("INSERT INTO board_items(board_id,video_id,note) VALUES (1,'saved000001','Original note')")
        conn.execute("UPDATE videos SET fetched_at=?, description='Old description' WHERE id='saved000001'", (iso(31),))
    fake.videos.clear()
    with pytest.raises(YouTubeError, match="Video not found"):
        sync.save_video(conn, yt, "https://www.youtube.com/watch?v=saved000001")
    result = conn.execute("SELECT title,description,fetched_at FROM videos WHERE id='saved000001'").fetchone()
    assert tuple(result) == ("Refresh required", None, None)
    assert conn.execute("SELECT note FROM board_items").fetchone()[0] == "Original note"


def test_detail_projection_survives_sweep_after_row_read(tmp_path, monkeypatch):
    path = tmp_path / "detail.db"
    conn, sweeper = db.connect(path), db.connect(path)
    db.init(conn)
    seed(conn, CHANNEL_ID, [("v1", "Current title", 4, 1)])
    with conn:
        conn.execute("UPDATE videos SET fetched_at=?,description='Current description'", (iso(1),))
    original = queries._video

    def after_row_read(row):
        projected = original(row)
        with sweeper:
            sweeper.execute("UPDATE videos SET fetched_at=?", (iso(31),))
        retention.scrub(sweeper)
        return projected

    monkeypatch.setattr(queries, "_video", after_row_read)
    result = queries.video_detail(conn, "v1")
    assert result["title"] == "Current title"
    assert result["description"] == "Current description"
    assert conn.execute("SELECT COUNT(*) FROM videos").fetchone()[0] == 0
    conn.close()
    sweeper.close()


def test_runtime_without_rollout_does_not_destroy_history_or_collect(tmp_path, monkeypatch, fake):
    from fastapi.testclient import TestClient
    from ytiq import app as app_module, auth
    from tests.conftest import EMAIL, PASSWORD

    path = tmp_path / "existing.db"
    monkeypatch.setattr(config, "DB_PATH", path)
    monkeypatch.setattr(config, "RETENTION_ENABLED", False)
    conn = db.connect(path)
    db.init(conn)
    seed(conn, CHANNEL_ID, [("saved000001", "External old title", 8, 50), ("fresh000001", "Current title", 2, 1)])
    auth.set_user(conn, EMAIL, PASSWORD)
    with conn:
        conn.execute("UPDATE videos SET fetched_at=? WHERE id='saved000001'", (iso(31),))
        conn.execute("UPDATE videos SET fetched_at=? WHERE id='fresh000001'", (iso(1),))
        conn.execute("INSERT INTO boards(id,name) VALUES (1,'Editorial')")
        conn.execute("INSERT INTO board_items(board_id,video_id,note) VALUES (1,'saved000001','Original note')")
        conn.execute("INSERT INTO video_transcripts(video_id,content,fetched_at) VALUES ('saved000001','External transcript',?)", (iso(31),))
        conn.execute("INSERT INTO video_snapshots(video_id,taken_at,view_count) VALUES ('saved000001',?,99)", (iso(31),))

    # Existing database opens with stale source reads masked, but no destructive scrub.
    with TestClient(app_module.app) as api:
        assert api.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD}).status_code == 200
        assert api.get("/api/status").json()["retention"] == {"enabled": False, "healthy": None, "last_success_at": None}
        assert api.post("/api/refresh").status_code == 503
        assert api.get("/api/videos?sort=score").status_code == 403
        assert [v["id"] for v in api.get("/api/videos").json()] == ["fresh000001"]
        assert api.get("/api/boards/1").json()["items"][0]["title"] == "Refresh required"
        assert api.patch("/api/boards/1/items/saved000001", json={"note": "Updated original note"}).status_code == 200
        assert conn.execute("SELECT title FROM videos WHERE id='saved000001'").fetchone()[0] == "External old title"
        assert conn.execute("SELECT COUNT(*) FROM video_snapshots").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM video_transcripts").fetchone()[0] == 1

    # Source collection is blocked before any API request.
    from ytiq.youtube import YouTubeError
    class NoSource:
        def videos(self, *_):
            pytest.fail("unexpected source fetch")
        def channel(self, *_):
            pytest.fail("unexpected channel fetch")
    with pytest.raises(YouTubeError, match="Source collection paused"):
        sync.save_video(conn, NoSource(), "https://www.youtube.com/watch?v=saved000001")
    with pytest.raises(YouTubeError, match="Source collection paused"):
        sync.add_channel(conn, NoSource(), "@test")

    # Only explicit runtime opt-in starts retention of this disposable database.
    monkeypatch.setattr(config, "RETENTION_ENABLED", True)
    with TestClient(app_module.app):
        assert conn.execute("SELECT title FROM videos WHERE id='saved000001'").fetchone()[0] == "Refresh required"
        assert conn.execute("SELECT COUNT(*) FROM video_snapshots").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM video_transcripts").fetchone()[0] == 0
        assert conn.execute("SELECT note FROM board_items").fetchone()[0] == "Updated original note"
    conn.close()


def test_authenticated_maintenance_wake_proves_each_sweep(client, monkeypatch, fake):
    """An already-running service must scrub on wake, not return stale health."""
    import os
    import time

    from ytiq import app as app_module

    fake.add_channel()
    fake.add_video("saved000001", 123, 1)
    fake.add_video("old00000001", 456, 2)
    assert client.post("/api/channels", json={"input": "@test"}).status_code == 201
    with db.connect() as conn:
        conn.execute("UPDATE channels SET refreshed_at=?", (iso(31),))
        conn.execute("UPDATE videos SET fetched_at=?", (iso(31),))
        conn.execute("INSERT INTO boards(id,name) VALUES (1,'Editorial')")
        conn.execute("INSERT INTO board_items(board_id,video_id,note) VALUES (1,'saved000001','Original note')")
        conn.execute("INSERT INTO video_transcripts(video_id,content,fetched_at) VALUES ('saved000001','External transcript',?)", (iso(1),))
        conn.execute("INSERT INTO video_snapshots(video_id,taken_at,view_count) VALUES ('saved000001',?,333)", (iso(1),))
    avatar = config.AVATAR_DIR / f"{CHANNEL_ID}.jpg"
    assert avatar.exists()
    old = time.time() - 31 * 86400
    os.utime(avatar, (old, old))
    unrelated = config.AVATAR_DIR / "keep-my-art.jpg"
    unrelated.write_bytes(b"user file")
    before_calls = list(fake.calls)

    # No session cookie, or rollout disabled: no scrub.
    session = client.cookies.get(app_module.SESSION_COOKIE)
    client.cookies.clear()
    assert client.post("/api/retention/maintain").status_code == 401
    client.cookies.set(app_module.SESSION_COOKIE, session)
    with monkeypatch.context() as m:
        m.setattr(config, "RETENTION_ENABLED", False)
        assert client.post("/api/retention/maintain").status_code == 503
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM video_snapshots").fetchone()[0] == 1

    with monkeypatch.context() as m:
        def fail():
            raise OSError("simulated disk error")
        m.setattr(retention, "maintain", fail)
        assert client.post("/api/retention/maintain").status_code == 503
        assert client.get("/api/status").json()["retention"]["healthy"] is False

    response = client.post("/api/retention/maintain")
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["healthy"] and result["last_success_at"]
    assert result["counts"]["expired_videos"] == 2
    assert result["counts"]["expired_channels"] == 1
    assert result["counts"]["snapshots"] == 1 and result["counts"]["transcripts"] == 1
    assert result["counts"]["avatars_removed"] == 1
    with db.connect() as conn:
        assert conn.execute("SELECT title FROM videos WHERE id='saved000001'").fetchone()[0] == "Refresh required"
        assert conn.execute("SELECT COUNT(*) FROM videos WHERE id='old00000001'").fetchone()[0] == 0
        assert conn.execute("SELECT title FROM channels").fetchone()[0] == "Refresh required"
        assert conn.execute("SELECT note FROM board_items").fetchone()[0] == "Original note"
        assert conn.execute("SELECT COUNT(*) FROM video_snapshots").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM video_transcripts").fetchone()[0] == 0
    assert not avatar.exists() and unrelated.read_bytes() == b"user file"
    assert before_calls == fake.calls
    # A new request does real work again and is safe to repeat.
    assert client.post("/api/retention/maintain").json()["counts"]["expired_videos"] == 0
