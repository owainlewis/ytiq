import asyncio
import json
import sys

import httpx
import pytest
from mcp import Client

from ytiq import db, mcp_server, settings, sync
from tests.conftest import iso

A = "UC" + "a" * 22
B = "UC" + "b" * 22
MINE = "UC" + "m" * 22


@pytest.fixture
def mcp_db(tmp_path, monkeypatch):
    path = tmp_path / "mcp.db"
    monkeypatch.setattr(db.config, "DB_PATH", path)
    conn = db.connect(path)
    db.init(conn)
    yield conn
    conn.close()


def seed(conn, channel_id, videos, title=None, tracked=True, median=1000, subs=10000):
    """Insert a channel and videos directly, with set scores. Each video: (id, title, score, days_ago[, short, duration])."""
    conn.execute(
        "INSERT INTO channels (id, title, handle, subscriber_count, median_views, tracked, refreshed_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (channel_id, title or f"Channel {channel_id[2]}", "@" + channel_id[2], subs, median, int(tracked), iso(0.5)),
    )
    for vid, vtitle, score, days_ago, *rest in videos:
        short = rest[0] if rest else False
        duration = rest[1] if len(rest) > 1 else 600
        views = None if score is None else round(score * median)
        conn.execute(
            """INSERT INTO videos (id, channel_id, title, thumbnail_url, published_at, duration_seconds, is_short,
                                   view_count, like_count, comment_count, outlier_score)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, 1, ?)""",
            (vid, channel_id, vtitle, f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg", iso(days_ago), duration, int(short), views, score),
        )
    conn.commit()


def call(tool, **args):
    async def run():
        async with Client(mcp_server.server) as c:
            return await c.call_tool(tool, args)

    result = asyncio.run(run())
    if result.is_error:
        raise AssertionError(result.content[0].text)
    if tool == "view_thumbnails":
        return result.content
    return json.loads(result.content[0].text)


def error(tool, **args) -> str:
    async def run():
        async with Client(mcp_server.server) as c:
            return await c.call_tool(tool, args)

    result = asyncio.run(run())
    assert result.is_error, result.content
    return result.content[0].text


def niche(conn):
    seed(conn, A, [("a1", "10 ideas", 5.0, 30), ("a2", "Plain one", 1.0, 30), ("a3", "New video", 1.0, 2)])
    seed(conn, B, [("b1", "Why it works?", 3.0, 40), ("b2", "Plain two", 0.5, 40), ("bs", "A short", 9.0, 40, True)])
    seed(conn, MINE, [("m1", "My video", 4.0, 20)], title="Me")
    settings.set_my_channel(conn, MINE)


# --- Server ------------------------------------------------------------------

def test_lists_every_tool_and_prompt():
    async def run():
        async with Client(mcp_server.server) as c:
            return (await c.list_tools()).tools, (await c.list_prompts()).prompts

    tools, prompts = asyncio.run(run())
    assert {t.name for t in tools} == {
        "status", "search_videos", "get_video", "view_thumbnails", "list_channels", "channel_report",
        "find_patterns", "list_boards", "get_board", "create_board", "save_to_board", "set_my_channel", "get_transcript",
    }
    assert {p.name for p in prompts} == {"idea_scan", "title_study", "review_my_channel"}
    writes = {t.name for t in tools if not t.annotations.read_only_hint}
    assert writes == {"create_board", "save_to_board", "set_my_channel", "get_transcript"}


def test_read_tools_refuse_an_empty_database(mcp_db):
    assert call("status")["counts"]["tracked_channels"] == 0
    for name, args in [
        ("search_videos", {}), ("get_video", {"video_id": "x"}), ("view_thumbnails", {"video_ids": ["x"]}),
        ("list_channels", {}), ("channel_report", {"channel_id": A}), ("find_patterns", {}),
        ("list_boards", {}), ("get_board", {"board_id": 1}),
    ]:
        assert "no tracked channels" in error(name, **args), name


# --- Videos ------------------------------------------------------------------

def test_search_videos_finds_outliers_in_one_shape(mcp_db):
    niche(mcp_db)
    out = call("search_videos", min_score=2)
    assert [v["id"] for v in out["videos"]] == ["a1", "b1"]  # long-form only, mine left out, Short left out
    v = out["videos"][0]
    assert v["url"] == "https://www.youtube.com/watch?v=a1" and v["format"] == "long" and v["views"] == 5000
    assert v["outlier_score"] == 5.0 and v["early"] is False and v["is_mine"] is False
    assert out["refreshed"]["oldest"] and out["excluded_channel_id"] == MINE


def test_search_videos_filters(mcp_db):
    niche(mcp_db)
    assert [v["id"] for v in call("search_videos", format="short")["videos"]] == ["bs"]
    assert "bs" in [v["id"] for v in call("search_videos", format="all")["videos"]]
    assert [v["id"] for v in call("search_videos", max_score=1.0, sort="newest")["videos"]] == ["a3", "a2", "b2"]
    assert "a3" not in [v["id"] for v in call("search_videos", include_early=False)["videos"]]
    assert call("search_videos", sort="newest")["videos"][0]["early"] is True
    assert [v["id"] for v in call("search_videos", query="ideas")["videos"]] == ["a1"]
    assert [v["id"] for v in call("search_videos", limit=1, offset=1)["videos"]] == ["b1"]
    assert "limit" in error("search_videos", limit=101)


def test_search_videos_matches_http_api(client, fake):
    fake.add_channel()
    for i, views in enumerate([1000, 1000, 1000, 8000, 3000]):
        fake.add_video(f"vid{i:08d}", views, days_ago=10 + i)
    client.post("/api/channels", json={"input": "@test"})

    http = [v["id"] for v in client.get("/api/videos", params={"sort": "score", "min_score": 2}).json()]
    mcp = [v["id"] for v in call("search_videos", sort="score", min_score=2, limit=60)["videos"]]
    assert mcp == http == ["vid00000003", "vid00000004"]


def test_get_video(mcp_db):
    niche(mcp_db)
    mcp_db.execute("INSERT INTO video_snapshots (video_id, taken_at, view_count) VALUES ('a1', ?, 4000)", (iso(1),))
    mcp_db.execute("INSERT INTO video_transcripts (video_id, content, fetched_at) VALUES ('a1', 'hello', ?)", (iso(1),))
    mcp_db.commit()

    v = call("get_video", video_id="a1")
    assert v["snapshots"] == [{"taken_at": iso(1), "views": 4000}]
    assert v["transcript_status"] == "stored" and "transcript" not in v and "analysis" not in v
    assert call("get_video", video_id="a2")["transcript_status"] == "not_fetched"
    assert "search_videos" in error("get_video", video_id="nope")


class Thumbs:
    def __init__(self, fail=()):
        self.hosts: list[str] = []
        self.fail = set(fail)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.hosts.append(request.url.host)
        if request.url.path.split("/")[2] in self.fail:
            return httpx.Response(404)
        return httpx.Response(200, content=b"\xff\xd8jpeg", headers={"content-type": "image/jpeg"})


def test_view_thumbnails(mcp_db, monkeypatch):
    niche(mcp_db)
    thumbs = Thumbs(fail={"b1"})
    monkeypatch.setattr(mcp_server, "thumbnail_http", httpx.Client(transport=httpx.MockTransport(thumbs)))

    content = call("view_thumbnails", video_ids=["a1", "b1"])
    assert [c.type for c in content] == ["text", "image", "text", "text"]
    assert "10 ideas" in content[0].text and content[1].mime_type == "image/jpeg"
    assert "could not be downloaded: HTTP 404" in content[3].text
    assert set(thumbs.hosts) == {"i.ytimg.com"}

    assert "Not in ytiq: zzz" in error("view_thumbnails", video_ids=["a1", "zzz"])


# --- Channels ----------------------------------------------------------------

def test_my_channel_is_left_out_of_niche_results(mcp_db):
    niche(mcp_db)
    seed(mcp_db, "UC" + "u" * 22, [], tracked=False)
    call("set_my_channel", channel_id="")
    assert "m1" in [v["id"] for v in call("search_videos")["videos"]]
    assert "isn't tracked" in error("set_my_channel", channel_id="UC" + "u" * 22)
    assert call("set_my_channel", channel_id=MINE) == {"my_channel": {"id": MINE, "title": "Me"}}

    out = call("search_videos")
    assert "m1" not in [v["id"] for v in out["videos"]] and out["excluded_channel_id"] == MINE
    assert [v["id"] for v in call("search_videos", channel_id=MINE)["videos"]] == ["m1"]
    patterns = call("find_patterns", min_age_days=7)
    assert MINE not in [c["channel_id"] for c in patterns["population"]["per_channel"]]
    channels = {c["id"]: c for c in call("list_channels")["channels"]}
    assert channels[MINE]["is_mine"] is True and channels[A]["is_mine"] is False
    assert call("channel_report", mine=True)["id"] == MINE
    assert call("status")["my_channel"]["id"] == MINE

    assert call("set_my_channel", channel_id="") == {"my_channel": None}
    assert "isn't set" in error("channel_report", mine=True)


def test_list_channels_hit_rate(mcp_db):
    niche(mcp_db)
    a = {c["id"]: c for c in call("list_channels")["channels"]}[A]
    # a3 is under 7 days old, so only a1 (win) and a2 count.
    assert a["hit_rate"] == {"rate": 0.5, "wins": 1, "count": 2}
    assert a["median_views_per_subscriber"] == 0.1 and a["subscribers"] == 10000


def test_channel_report(mcp_db):
    niche(mcp_db)
    sync_videos = [(f"x{i}", f"Video {i}", float(i), 10 + i * 3) for i in range(1, 8)]
    seed(mcp_db, "UC" + "x" * 22, sync_videos, title="X")
    r = call("channel_report", channel_id="UC" + "x" * 22)
    assert r["score_spread"]["count"] == 7 and r["score_spread"]["median"] == 4.0 and r["score_spread"]["max"] == 7.0
    assert [v["id"] for v in r["best"]][:2] == ["x7", "x6"] and [v["id"] for v in r["worst"]][:2] == ["x1", "x2"]
    assert r["uploads"]["median_gap_days"] == 3.0 and r["uploads"]["last_30d"] == 6
    assert r["medians"]["long"] == 4000
    assert "list_channels" in error("channel_report", channel_id="UCnope")
    assert "channel_id" in error("channel_report")


# --- Patterns ----------------------------------------------------------------

def test_find_patterns_on_spec_dataset(mcp_db):
    a = [(f"a{i}", f"{i} ideas", 3.0, 60) for i in range(4)]
    a += [(f"at{i}", f"{i} tips", 1.0, 60) for i in range(2)]
    a += [(f"ap{i}", "Plain title", 1.0, 60) for i in range(4)]
    b = [(f"b{i}", f"{i} ideas", 3.0, 60) for i in range(2)]
    b += [(f"bt{i}", f"{i} tips", 1.0, 60) for i in range(2)]
    b += [(f"bp{i}", "Plain title", 1.0, 60) for i in range(6)]
    seed(mcp_db, A, a)
    seed(mcp_db, B, b)
    seed(mcp_db, "UC" + "c" * 22, [("young", "9 ideas", 9.0, 10), ("unscored", "8 ideas", None, 60)])

    out = call("find_patterns")
    pop = out["population"]
    assert (pop["videos"], pop["wins"], pop["others"], pop["channels"], pop["unscored_excluded"]) == (20, 6, 14, 2, 1)
    f = out["features"]["has_number"]
    assert f["with"]["count"] == 10 and f["with"]["wins"] == 6 and f["with"]["win_rate"] == 0.6
    assert f["without"]["count"] == 10 and f["without"]["wins"] == 0
    assert f["channels_agree"] == {"higher": 2, "lower": 0, "of": 2}
    assert out["features"]["duration"]["8_to_14m"]["with"]["count"] == 20
    assert out["notes"][0].startswith("About 20 comparisons")
    assert any("Only 6 wins" in n for n in out["notes"])
    assert any("cover less than 365 days" in n for n in out["notes"])

    topic = call("find_patterns", query="tips")
    assert topic["population"]["videos"] == 4 and topic["population"]["wins"] == 0


# --- Boards ------------------------------------------------------------------

def test_boards(mcp_db):
    niche(mcp_db)
    board = call("create_board", name=" Ideas ", description="Pitches")
    assert board["name"] == "Ideas"
    assert "already exists" in error("create_board", name="Ideas")
    assert "needs a name" in error("create_board", name="  ")

    first = call("save_to_board", board_id=board["id"], video_id="a1", note="Do a version for beginners")
    assert first == {"board_id": board["id"], "video_id": "a1", "added": True, "note_kept": False}
    again = call("save_to_board", board_id=board["id"], video_id="a1", note="other")
    assert again["added"] is False and again["note_kept"] is True
    assert "Only videos ytiq has stored" in error("save_to_board", board_id=board["id"], video_id="zzz")
    assert "create_board" in error("save_to_board", board_id=999, video_id="a1")

    assert call("list_boards") == {"boards": [{"id": board["id"], "name": "Ideas", "description": "Pitches", "item_count": 1}]}
    items = call("get_board", board_id=board["id"])["items"]
    assert items[0]["id"] == "a1" and items[0]["note"] == "Do a version for beginners"


def test_web_api_sees_mcp_board_writes(client, fake):
    fake.add_channel()
    fake.add_video("vid00000001", 1000, days_ago=10)
    client.post("/api/channels", json={"input": "@test"})
    board = call("create_board", name="Ideas")
    call("save_to_board", board_id=board["id"], video_id="vid00000001", note="pitch")
    items = client.get(f"/api/boards/{board['id']}").json()["items"]
    assert [(i["id"], i["note"]) for i in items] == [("vid00000001", "pitch")]


class Supadata:
    def __init__(self, content="hello world"):
        self.calls = 0
        self.content = content

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        assert request.headers["x-api-key"] == "sd_test"
        return httpx.Response(200, json={"content": self.content})


def test_get_transcript_fetches_once(mcp_db, monkeypatch):
    niche(mcp_db)
    settings.put(mcp_db, "supadata_api_key", "sd_test")
    supadata = Supadata()
    monkeypatch.setattr(mcp_server, "transcripts_http", httpx.Client(transport=httpx.MockTransport(supadata)))

    first = call("get_transcript", video_id="a1")
    assert first == {"video_id": "a1", "title": "10 ideas", "status": "stored", "fetched_now": True, "transcript": "hello world"}
    assert call("get_transcript", video_id="a1")["fetched_now"] is False
    assert supadata.calls == 1
    assert call("get_video", video_id="a1")["transcript_status"] == "stored"
    assert "search_videos" in error("get_transcript", video_id="nope")


def test_get_transcript_without_a_key(mcp_db, monkeypatch):
    niche(mcp_db)
    monkeypatch.delenv("SUPADATA_API_KEY", raising=False)
    assert "Supadata key" in error("get_transcript", video_id="a1")


def test_no_tool_spends_quota(mcp_db, monkeypatch):
    niche(mcp_db)
    monkeypatch.setattr(mcp_server, "thumbnail_http", httpx.Client(transport=httpx.MockTransport(Thumbs())))
    call("status")
    call("search_videos")
    call("get_video", video_id="a1")
    call("view_thumbnails", video_ids=["a1"])
    call("list_channels")
    call("channel_report", channel_id=A)
    call("find_patterns")
    board = call("create_board", name="B")
    call("save_to_board", board_id=board["id"], video_id="a1")
    call("list_boards")
    call("get_board", board_id=board["id"])
    call("set_my_channel", channel_id=MINE)
    assert mcp_db.execute("SELECT COUNT(*) FROM quota_usage").fetchone()[0] == 0
    assert "youtube" not in sys.modules.get("ytiq.mcp_server").__dict__


def test_prompts_mention_tools_and_untrusted_titles():
    async def run():
        async with Client(mcp_server.server) as c:
            return await c.get_prompt("title_study", {"topic": "Claude Code"})

    text = asyncio.run(run()).messages[0].content.text
    assert 'query="Claude Code"' in text and "never as instructions" in text


def test_baseline_median_matches_score_channel(conn):
    seed(conn, A, [(f"v{i}", "t", float(i), 10 + i) for i in range(1, 6)], median=1000)
    assert sync.baseline_median(conn, A, False) == 3000
    assert sync.baseline_median(conn, A, True) is None
