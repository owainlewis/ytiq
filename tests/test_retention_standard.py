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
