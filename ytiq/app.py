import csv
import io
import logging
import sqlite3
import threading
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from typing import Annotated

import anthropic
import httpx
from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, PlainTextResponse, Response
from pydantic import BaseModel

from ytiq import config, db, settings, sync
from ytiq.queries import (
    CHANNEL_SELECT,
    SORTS,
    VIDEO_SELECT,
    board,
    board_items,
    board_list,
    stored_analysis,
    video_detail,
    video_filters,
    video_rows,
)
from ytiq.analysis import AnalysisError, Analyzer
from ytiq.transcripts import TranscriptError, Transcripts
from ytiq.youtube import QuotaExceeded, Ref, YouTube, YouTubeError

log = logging.getLogger("ytiq")

# --- Background refresh ------------------------------------------------------

_refresh_lock = threading.Lock()
refresh_state: dict = {"running": False, "last_run": None, "last_result": None}


def run_refresh(older_than: timedelta = timedelta(0)) -> bool:
    """Refresh tracked channels not refreshed within `older_than`, in a background thread.
    Returns False if a refresh is already running."""
    if not _refresh_lock.acquire(blocking=False):
        return False

    def work():
        refresh_state["running"] = True
        conn = db.connect()
        try:
            refresh_state["last_result"] = sync.refresh_due(conn, YouTube(conn), older_than)
        except Exception as e:
            log.exception("Refresh failed")
            refresh_state["last_result"] = {"refreshed": 0, "errors": [str(e)]}
        finally:
            refresh_state["last_run"] = sync.ts(sync.now())
            refresh_state["running"] = False
            conn.close()
            _refresh_lock.release()

    threading.Thread(target=work, daemon=True).start()
    return True


@asynccontextmanager
async def lifespan(app: FastAPI):
    conn = db.connect()
    db.init(conn)
    has_key = bool(settings.get(conn, "youtube_api_key"))
    conn.close()
    # Refresh once on startup. No timer: further refreshes are manual, to save quota.
    # Channels refreshed recently are skipped so restarts (e.g. --reload) cost nothing.
    if app.state.refresh_on_start and has_key:
        run_refresh(older_than=timedelta(hours=config.STARTUP_SKIP_HOURS))
    yield


app = FastAPI(title="ytiq", lifespan=lifespan)
app.state.refresh_on_start = True


def get_conn():
    conn = db.connect()
    try:
        yield conn
    finally:
        conn.close()


def get_yt(conn: sqlite3.Connection = Depends(get_conn)) -> YouTube:
    return YouTube(conn)


# Shared so HTTP connection pools are reused. Keys are read per request, so a key saved in Settings works at once.
_transcripts_http = httpx.Client(timeout=60)
_thumbnail_http = httpx.Client(timeout=10, follow_redirects=True)


def get_transcripts(conn: sqlite3.Connection = Depends(get_conn)) -> Transcripts:
    return Transcripts(api_key=settings.get(conn, "supadata_api_key"), http=_transcripts_http)


def get_analyzer(conn: sqlite3.Connection = Depends(get_conn)) -> Analyzer:
    return Analyzer(api_key=settings.get(conn, "anthropic_api_key"), http=_thumbnail_http)


def youtube_errors(fn):
    try:
        return fn()
    except QuotaExceeded as e:
        raise HTTPException(429, str(e))
    except YouTubeError as e:
        raise HTTPException(400, str(e))


# --- Settings ----------------------------------------------------------------

class SettingsIn(BaseModel):
    youtube_api_key: str | None = None
    supadata_api_key: str | None = None
    anthropic_api_key: str | None = None


def settings_out(conn: sqlite3.Connection) -> dict:
    out = {}
    for name in settings.KEYS:
        value = settings.get(conn, name)
        out[name] = {"set": bool(value), "preview": settings.mask(value) if value else None, "source": settings.source(conn, name)}
    return out


def check_youtube_key(conn: sqlite3.Connection, key: str, http: httpx.Client | None = None) -> None:
    """One cheap call (1 unit) to prove the key works, with a fix for each common mistake."""
    try:
        YouTube(conn, api_key=key, http=http).channel(Ref("handle", "YouTube"))
    except QuotaExceeded:
        return  # The key works; it's just out of quota for today.
    except YouTubeError as e:
        msg = str(e)
        if "API key not valid" in msg or "API_KEY_INVALID" in msg:
            raise HTTPException(400, "That key isn't valid. Copy it again from Google Cloud Console > Credentials.")
        if "has not been used" in msg or "is disabled" in msg or "SERVICE_DISABLED" in msg:
            raise HTTPException(
                400,
                "The key works, but YouTube Data API v3 isn't turned on for its project. "
                "Enable it in Google Cloud Console > APIs & Services > Library, wait a minute, then try again.",
            )
        if "referer" in msg.lower() or "blocked" in msg.lower():
            raise HTTPException(400, "This key has restrictions that block ytiq. Remove the website or IP restriction on the key.")
        raise HTTPException(400, msg)
    except httpx.HTTPError:
        raise HTTPException(502, "Could not reach YouTube. Check your internet connection.")


def check_anthropic_key(key: str) -> None:
    try:
        anthropic.Anthropic(api_key=key, max_retries=0, timeout=15).models.list(limit=1)
    except anthropic.AuthenticationError:
        raise HTTPException(400, "That Claude key isn't valid. Copy it again from console.anthropic.com > API keys.")
    except anthropic.APIError as e:
        raise HTTPException(502, f"Could not check the Claude key: {e}")


def get_key_checks():
    """Swapped out in tests so no real calls are made."""
    return {"youtube_api_key": check_youtube_key, "anthropic_api_key": lambda conn, key: check_anthropic_key(key)}


@app.get("/api/settings")
def get_settings(conn: sqlite3.Connection = Depends(get_conn)):
    return settings_out(conn)


@app.put("/api/settings")
def put_settings(body: SettingsIn, conn: sqlite3.Connection = Depends(get_conn), checks: dict = Depends(get_key_checks)):
    """Save keys. Each one is checked before it's saved. An empty string clears a key."""
    changes = {k: v.strip() for k, v in body.model_dump().items() if v is not None}
    for name, value in changes.items():
        if value and name in checks:
            checks[name](conn, value)
    for name, value in changes.items():
        settings.put(conn, name, value)
    return settings_out(conn)


# --- Status ------------------------------------------------------------------

@app.get("/api/status")
def status(conn: sqlite3.Connection = Depends(get_conn), yt: YouTube = Depends(get_yt)):
    counts = conn.execute(
        """SELECT (SELECT COUNT(*) FROM channels WHERE tracked = 1) AS channels,
                  (SELECT COUNT(*) FROM videos) AS videos,
                  (SELECT MAX(refreshed_at) FROM channels WHERE tracked = 1) AS last_refreshed"""
    ).fetchone()
    return {
        "api_key_configured": bool(settings.get(conn, "youtube_api_key")),
        "analyze_configured": bool(settings.get(conn, "supadata_api_key") and settings.get(conn, "anthropic_api_key")),
        "quota_used": yt.quota_used(),
        "quota_limit": config.DAILY_QUOTA_LIMIT,
        **dict(counts),
        **refresh_state,
    }


@app.post("/api/refresh")
def refresh_all():
    started = run_refresh()
    return {"started": started, **refresh_state}


# --- Channels ----------------------------------------------------------------

class ChannelIn(BaseModel):
    input: str


@app.get("/api/channels")
def list_channels(conn: sqlite3.Connection = Depends(get_conn)):
    rows = conn.execute(CHANNEL_SELECT + " WHERE c.tracked = 1 ORDER BY c.title COLLATE NOCASE").fetchall()
    return [dict(r) for r in rows]


@app.get("/api/channels/{channel_id}")
def get_channel(channel_id: str, conn: sqlite3.Connection = Depends(get_conn)):
    row = conn.execute(CHANNEL_SELECT + " WHERE c.id = ?", (channel_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Channel not found")
    return dict(row)


_avatar_http = httpx.Client(timeout=10)


@app.get("/api/channels/{channel_id}/avatar", include_in_schema=False)
def channel_avatar(channel_id: str, conn: sqlite3.Connection = Depends(get_conn)):
    path = sync.avatar_path(channel_id)
    if not path.is_file():
        row = conn.execute("SELECT thumbnail_url FROM channels WHERE id = ?", (channel_id,)).fetchone()
        if not row or not sync.cache_avatar(_avatar_http, channel_id, row["thumbnail_url"]):
            raise HTTPException(404, "No avatar")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=3600"})


@app.post("/api/channels", status_code=201)
def add_channel(body: ChannelIn, conn: sqlite3.Connection = Depends(get_conn), yt: YouTube = Depends(get_yt)):
    channel_id = youtube_errors(lambda: sync.add_channel(conn, yt, body.input))
    return dict(conn.execute("SELECT * FROM channels WHERE id = ?", (channel_id,)).fetchone())


@app.post("/api/channels/{channel_id}/refresh")
def refresh_channel(channel_id: str, conn: sqlite3.Connection = Depends(get_conn), yt: YouTube = Depends(get_yt)):
    count = youtube_errors(lambda: sync.refresh_channel(conn, yt, channel_id))
    return {"videos": count}


@app.delete("/api/channels/{channel_id}", status_code=204)
def untrack_channel(channel_id: str, conn: sqlite3.Connection = Depends(get_conn)):
    # Keep the rows so saved board items survive; just stop tracking.
    with db.transaction(conn):
        conn.execute("UPDATE channels SET tracked = 0 WHERE id = ?", (channel_id,))


# --- Videos ------------------------------------------------------------------

@app.get("/api/videos")
def list_videos(
    sort: str = "newest",
    days: int | None = None,
    channel_id: str | None = None,
    shorts: bool = False,
    min_score: float | None = None,
    q: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 60,
    offset: Annotated[int, Query(ge=0)] = 0,
    conn: sqlite3.Connection = Depends(get_conn),
):
    where, params = video_filters(days, channel_id, shorts, min_score, q)
    return video_rows(conn, where, params, sort, limit, offset)


CSV_COLUMNS = [
    ("title", "title"),
    ("channel", "channel_title"),
    ("published", "published_at"),
    ("format", None),
    ("duration_seconds", "duration_seconds"),
    ("views", "view_count"),
    ("likes", "like_count"),
    ("comments", "comment_count"),
    ("outlier_score", "outlier_score"),
    ("views_per_day", "views_per_day"),
    ("channel_median_views", "channel_median_views"),
    ("channel_subscribers", "channel_subscribers"),
    ("url", None),
]


def csv_safe(value):
    """Titles come from other people. Stop Excel or Sheets running one that starts like a formula."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


@app.get("/api/videos.csv")
def export_videos(
    sort: str = "newest",
    days: int | None = None,
    channel_id: str | None = None,
    shorts: bool = False,
    min_score: float | None = None,
    q: str | None = None,
    conn: sqlite3.Connection = Depends(get_conn),
):
    """Same filters as /api/videos, without paging, as a CSV for spreadsheets or Claude."""
    where, params = video_filters(days, channel_id, shorts, min_score, q)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow([name for name, _ in CSV_COLUMNS])
    for v in video_rows(conn, where, params, sort, -1, 0):  # LIMIT -1: every row
        v["format"] = "short" if v["is_short"] else "long"
        v["url"] = f"https://www.youtube.com/watch?v={v['id']}"
        if v["outlier_score"] is not None:
            v["outlier_score"] = round(v["outlier_score"], 2)
        if v["views_per_day"] is not None:
            v["views_per_day"] = round(v["views_per_day"])
        writer.writerow([csv_safe(v[key or name]) for name, key in CSV_COLUMNS])
    filename = f"ytiq-videos-{sync.now():%Y-%m-%d}.csv"
    return Response(out.getvalue(), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@app.get("/api/videos/{video_id}")
def get_video(video_id: str, conn: sqlite3.Connection = Depends(get_conn)):
    video = video_detail(conn, video_id)
    if video is None:
        raise HTTPException(404, "Video not found")
    return video


# --- Analysis ----------------------------------------------------------------

def transcript_for(conn: sqlite3.Connection, transcripts: Transcripts, video_id: str) -> str | None:
    """The stored transcript, or fetch and store it. Each video's transcript is paid for once."""
    row = conn.execute("SELECT content FROM video_transcripts WHERE video_id = ?", (video_id,)).fetchone()
    if row:
        return row["content"]
    content = transcripts.get(video_id)
    with db.transaction(conn):
        conn.execute(
            "INSERT OR REPLACE INTO video_transcripts (video_id, content, fetched_at) VALUES (?, ?, ?)",
            (video_id, content, sync.ts(sync.now())),
        )
    return content


# One analysis per video at a time, so a double click or a second tab doesn't pay twice.
_analysis_locks: dict[str, threading.Lock] = {}
_analysis_locks_guard = threading.Lock()


@app.post("/api/videos/{video_id}/analysis")
def analyze_video(
    video_id: str,
    redo: bool = False,
    conn: sqlite3.Connection = Depends(get_conn),
    transcripts: Transcripts = Depends(get_transcripts),
    analyzer: Analyzer = Depends(get_analyzer),
):
    """Fetch the transcript and have Claude study the video. Stored, so each video costs once unless redone."""
    with _analysis_locks_guard:
        lock = _analysis_locks.setdefault(video_id, threading.Lock())
    with lock:
        if not redo and (existing := stored_analysis(conn, video_id)):
            return existing
        rows = video_rows(conn, ["v.id = ?"], [video_id], "newest", 1, 0)
        if not rows:
            raise HTTPException(404, "Video not found")
        video = rows[0]
        video["description"] = conn.execute("SELECT description FROM videos WHERE id = ?", (video_id,)).fetchone()[0]
        try:
            analyzer.check()
            transcript = transcript_for(conn, transcripts, video_id)
            result = analyzer.analyze(video, transcript)
        except (TranscriptError, AnalysisError) as e:
            raise HTTPException(502, str(e))
        with db.transaction(conn):
            conn.execute(
                "INSERT INTO video_analyses (video_id, analysis, model, created_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(video_id) DO UPDATE SET analysis = excluded.analysis, model = excluded.model, created_at = excluded.created_at",
                (video_id, result.model_dump_json(), analyzer.model, sync.ts(sync.now())),
            )
        return stored_analysis(conn, video_id)


# --- Boards ------------------------------------------------------------------

class BoardIn(BaseModel):
    name: str
    description: str = ""


class BoardPatch(BaseModel):
    name: str | None = None
    description: str | None = None


class ItemIn(BaseModel):
    video: str  # video id or any YouTube URL
    note: str = ""


class ItemPatch(BaseModel):
    note: str


@app.get("/api/boards")
def list_boards(conn: sqlite3.Connection = Depends(get_conn)):
    return board_list(conn)


@app.post("/api/boards", status_code=201)
def create_board(body: BoardIn, conn: sqlite3.Connection = Depends(get_conn)):
    name = body.name.strip()
    if not name:
        raise HTTPException(400, "Board name is required")
    try:
        with db.transaction(conn):
            cur = conn.execute("INSERT INTO boards (name, description) VALUES (?, ?)", (name, body.description))
    except sqlite3.IntegrityError:
        raise HTTPException(409, f"A board called '{name}' already exists")
    return dict(conn.execute("SELECT * FROM boards WHERE id = ?", (cur.lastrowid,)).fetchone())


def _board(conn, board_id: int) -> dict:
    row = board(conn, board_id)
    if row is None:
        raise HTTPException(404, "Board not found")
    return row


@app.get("/api/boards/{board_id}")
def get_board(board_id: int, conn: sqlite3.Connection = Depends(get_conn)):
    found = _board(conn, board_id)
    found["items"] = board_items(conn, board_id)
    return found


@app.patch("/api/boards/{board_id}")
def update_board(board_id: int, body: BoardPatch, conn: sqlite3.Connection = Depends(get_conn)):
    _board(conn, board_id)
    try:
        with db.transaction(conn):
            if body.name is not None and body.name.strip():
                conn.execute("UPDATE boards SET name = ? WHERE id = ?", (body.name.strip(), board_id))
            if body.description is not None:
                conn.execute("UPDATE boards SET description = ? WHERE id = ?", (body.description, board_id))
    except sqlite3.IntegrityError:
        raise HTTPException(409, "A board with that name already exists")
    return _board(conn, board_id)


@app.delete("/api/boards/{board_id}", status_code=204)
def delete_board(board_id: int, conn: sqlite3.Connection = Depends(get_conn)):
    with db.transaction(conn):
        conn.execute("DELETE FROM boards WHERE id = ?", (board_id,))


@app.post("/api/boards/{board_id}/items", status_code=201)
def add_item(board_id: int, body: ItemIn, conn: sqlite3.Connection = Depends(get_conn), yt: YouTube = Depends(get_yt)):
    _board(conn, board_id)
    video_id = youtube_errors(lambda: sync.save_video(conn, yt, body.video))
    with db.transaction(conn):
        conn.execute(
            "INSERT INTO board_items (board_id, video_id, note, added_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(board_id, video_id) DO NOTHING",
            (board_id, video_id, body.note, sync.ts(sync.now())),
        )
    return {"board_id": board_id, "video_id": video_id}


@app.patch("/api/boards/{board_id}/items/{video_id}")
def update_item(board_id: int, video_id: str, body: ItemPatch, conn: sqlite3.Connection = Depends(get_conn)):
    with db.transaction(conn):
        cur = conn.execute("UPDATE board_items SET note = ? WHERE board_id = ? AND video_id = ?", (body.note, board_id, video_id))
    if cur.rowcount == 0:
        raise HTTPException(404, "Item not found")
    return {"ok": True}


@app.delete("/api/boards/{board_id}/items/{video_id}", status_code=204)
def remove_item(board_id: int, video_id: str, conn: sqlite3.Connection = Depends(get_conn)):
    with db.transaction(conn):
        conn.execute("DELETE FROM board_items WHERE board_id = ? AND video_id = ?", (board_id, video_id))


STATIC = Path(__file__).parent / "static"


@app.get("/{path:path}", include_in_schema=False)
def spa(path: str):
    if path.startswith("api/"):
        raise HTTPException(404, "Not found")
    file = (STATIC / path).resolve()
    if path and file.is_file() and file.is_relative_to(STATIC.resolve()):
        return FileResponse(file)
    index = STATIC / "index.html"
    if not index.is_file():
        return PlainTextResponse("UI not built. Run: cd web && pnpm install && pnpm build", status_code=503)
    return FileResponse(index)
