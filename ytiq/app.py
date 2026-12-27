import asyncio
import csv
import io
import logging
import sqlite3
import threading
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path

import httpx
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel

from ytiq import auth, config, db, mcp_server, retention, settings, sync
from ytiq.queries import channel_select, fresh, board, board_items, board_list, video_detail, video_filters, video_rows
from ytiq.youtube import QuotaExceeded, Ref, YouTube, YouTubeError

log = logging.getLogger("ytiq")

# --- Background refresh ------------------------------------------------------

_refresh_lock = threading.Lock()
_retention_lock = threading.Lock()
refresh_state: dict = {"running": False, "last_run": None, "last_result": None}
retention_state: dict = {"last_success_at": None, "healthy": None}


def maintain_once() -> dict:
    # Serialize explicit wakes and the periodic sweep. Each successful wake is
    # a new completed sweep, not just a process-alive signal.
    with _retention_lock:
        try:
            counts = retention.maintain()
        except Exception:
            retention_state["healthy"] = False
            raise
        retention_state.update(last_success_at=sync.ts(sync.now()), healthy=True)
        return {**retention_state, "counts": counts}


async def maintain_periodically(stop: asyncio.Event) -> None:
    """Run once an hour while the service is up. No network work."""
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=retention.INTERVAL_SECONDS)
        except TimeoutError:
            try:
                await asyncio.to_thread(maintain_once)
            except Exception:
                log.exception("Retention maintenance failed")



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


# --- MCP at /mcp ---------------------------------------------------------------

class McpEndpoint:
    """ASGI middleware: /mcp goes to the MCP server after a bearer token check; everything else to FastAPI.
    The MCP app is rebuilt in each lifespan, because its session manager can only run once."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] not in ("/mcp", "/mcp/"):
            return await self.app(scope, receive, send)
        token = dict(scope["headers"]).get(b"authorization", b"").decode()
        conn = db.connect()
        try:
            user_id = auth.token_user(conn, token.removeprefix("Bearer ").strip() if token.startswith("Bearer ") else None)
        finally:
            conn.close()
        if user_id is None:
            response = JSONResponse(
                {"detail": "Send a ytiq token: Authorization: Bearer ytiq_... Create one in ytiq Settings."},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
            return await response(scope, receive, send)
        scope = {**scope, "path": "/mcp", "raw_path": b"/mcp"}
        await scope["app"].state.mcp_app(scope, receive, send)


def build_mcp_app():
    return mcp_server.server.streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=True,
        json_response=True,
        # DNS rebinding protection guards unauthenticated local servers. Every request here needs a token.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    conn = db.connect()
    db.init(conn)
    auth.ensure_default_user(conn)
    has_key = bool(settings.get(conn, "youtube_api_key"))
    conn.close()
    # Refresh once on startup. No timer: further refreshes are manual, to save quota.
    # Channels refreshed recently are skipped so restarts (e.g. --reload) cost nothing.
    if app.state.refresh_on_start and has_key and config.ANALYTICS_APPROVED:
        run_refresh(older_than=timedelta(hours=config.STARTUP_SKIP_HOURS))
    stop = asyncio.Event()
    maintenance = None
    retention_state.update(last_success_at=None, healthy=None)
    if not config.ANALYTICS_APPROVED and config.RETENTION_ENABLED:
        # Fail closed on startup if previously retained local data cannot be scrubbed.
        await asyncio.to_thread(maintain_once)
        maintenance = asyncio.create_task(maintain_periodically(stop))
    try:
        app.state.mcp_app = build_mcp_app()
        async with mcp_server.server.session_manager.run():
            yield
    finally:
        stop.set()
        if maintenance:
            await maintenance


# No /docs or /openapi.json: the service is public, and nothing uses them.
app = FastAPI(title="ytiq", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.state.refresh_on_start = True
app.add_middleware(McpEndpoint)


@app.middleware("http")
async def no_framing(request: Request, call_next):
    """The app is public, so no other site may frame it to trick a click."""
    response = await call_next(request)
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Content-Security-Policy"] = "frame-ancestors 'none'"
    return response


def get_conn():
    conn = db.connect()
    try:
        yield conn
    finally:
        conn.close()


def get_yt(conn: sqlite3.Connection = Depends(get_conn)) -> YouTube:
    return YouTube(conn)


def youtube_errors(fn):
    try:
        return fn()
    except QuotaExceeded as e:
        raise HTTPException(429, str(e))
    except YouTubeError as e:
        raise HTTPException(400, str(e))


# --- Sign-in -----------------------------------------------------------------

SESSION_COOKIE = "ytiq_session"
login_limiter = auth.LoginLimiter()


def current_user(request: Request, conn: sqlite3.Connection = Depends(get_conn)) -> sqlite3.Row:
    user = auth.session_user(conn, request.cookies.get(SESSION_COOKIE))
    if user is None:
        raise HTTPException(401, "Sign in to ytiq.")
    return user


# Every route on `api` needs a signed-in user. Sign-in routes are on `app` itself.
api = APIRouter(prefix="/api", dependencies=[Depends(current_user)])


class LoginIn(BaseModel):
    email: str
    password: str


def is_https(request: Request) -> bool:
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"


@app.post("/api/auth/login")
def login(body: LoginIn, request: Request, response: Response, conn: sqlite3.Connection = Depends(get_conn)):
    if not login_limiter.try_attempt(body.email):
        raise HTTPException(429, "Too many failed sign-ins. Wait 15 minutes and try again.")
    user_id = auth.check_login(conn, body.email, body.password)
    if user_id is None:
        raise HTTPException(401, "That email and password don't match.")
    login_limiter.succeeded(body.email)
    response.set_cookie(
        SESSION_COOKIE,
        auth.create_session(conn, user_id),
        max_age=auth.SESSION_DAYS * 86400,
        httponly=True,
        samesite="lax",
        secure=is_https(request),
    )
    return {"email": conn.execute("SELECT email FROM users WHERE id = ?", (user_id,)).fetchone()["email"]}


@app.post("/api/auth/logout", status_code=204)
def logout(request: Request, response: Response, conn: sqlite3.Connection = Depends(get_conn)):
    auth.end_session(conn, request.cookies.get(SESSION_COOKIE))
    response.delete_cookie(SESSION_COOKIE)


@app.get("/api/auth/me")
def me(request: Request, conn: sqlite3.Connection = Depends(get_conn)):
    user = auth.session_user(conn, request.cookies.get(SESSION_COOKIE))
    if user is None:
        # has_users tells a fresh install to make an account first.
        return JSONResponse({"detail": "Sign in to ytiq.", "has_users": auth.has_users(conn)}, status_code=401)
    return {"email": user["email"]}


# --- MCP tokens --------------------------------------------------------------

class TokenIn(BaseModel):
    name: str = "Claude"


@api.get("/tokens")
def list_tokens(user=Depends(current_user), conn: sqlite3.Connection = Depends(get_conn)):
    return auth.list_tokens(conn, user["id"])


@api.post("/tokens", status_code=201)
def create_token(body: TokenIn, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_conn)):
    """The full token is in this answer only."""
    return auth.create_token(conn, user["id"], body.name)


@api.delete("/tokens/{token_id}", status_code=204)
def delete_token(token_id: int, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_conn)):
    if not auth.delete_token(conn, user["id"], token_id):
        raise HTTPException(404, "Token not found")


# --- Settings ----------------------------------------------------------------

class SettingsIn(BaseModel):
    youtube_api_key: str | None = None
    supadata_api_key: str | None = None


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


def get_key_checks():
    """Swapped out in tests so no real calls are made."""
    return {"youtube_api_key": check_youtube_key}


@api.get("/settings")
def get_settings(conn: sqlite3.Connection = Depends(get_conn)):
    return settings_out(conn)


@api.put("/settings")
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

@api.get("/status")
def status(conn: sqlite3.Connection = Depends(get_conn), yt: YouTube = Depends(get_yt)):
    counts = conn.execute(
        f"""SELECT (SELECT COUNT(*) FROM channels WHERE tracked = 1) AS channels,
                  (SELECT COUNT(*) FROM videos WHERE {fresh('fetched_at') if not config.ANALYTICS_APPROVED else '1'}) AS videos,
                  (SELECT MAX(refreshed_at) FROM channels WHERE tracked = 1) AS last_refreshed"""
    ).fetchone()
    return {
        "api_key_configured": bool(settings.get(conn, "youtube_api_key")),
        "transcripts_configured": config.ANALYTICS_APPROVED and bool(settings.get(conn, "supadata_api_key")),
        "quota_used": yt.quota_used(),
        "quota_limit": config.DAILY_QUOTA_LIMIT,
        "analytics_approved": config.ANALYTICS_APPROVED,
        "metadata_retention_days": config.METADATA_RETENTION_DAYS,
        "retention": {**retention_state, "enabled": config.RETENTION_ENABLED},
        **dict(counts),
        **refresh_state,
    }


@api.post("/retention/maintain")
def retention_wake():
    """Authenticated, explicit maintenance wake; requires the approved rollout flag."""
    if config.ANALYTICS_APPROVED or not config.RETENTION_ENABLED:
        raise HTTPException(503, "Standard-mode retention rollout is not enabled")
    try:
        return maintain_once()
    except Exception:
        log.exception("Explicit retention maintenance failed")
        raise HTTPException(503, "Retention maintenance failed")


@api.post("/refresh")
def refresh_all():
    if not config.ANALYTICS_APPROVED and not config.RETENTION_ENABLED:
        raise HTTPException(503, "Source collection paused pending approved retention rollout")
    started = run_refresh()
    return {"started": started, **refresh_state}


# --- Channels ----------------------------------------------------------------

class ChannelIn(BaseModel):
    input: str


@api.get("/channels")
def list_channels(conn: sqlite3.Connection = Depends(get_conn)):
    rows = conn.execute(channel_select() + " WHERE c.tracked = 1 ORDER BY title COLLATE NOCASE, c.id").fetchall()
    return [dict(r) for r in rows]


@api.get("/channels/{channel_id}")
def get_channel(channel_id: str, conn: sqlite3.Connection = Depends(get_conn)):
    row = conn.execute(channel_select() + " WHERE c.id = ?", (channel_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Channel not found")
    return dict(row)


_avatar_http = httpx.Client(timeout=10)


@api.get("/channels/{channel_id}/avatar", include_in_schema=False)
def channel_avatar(channel_id: str, conn: sqlite3.Connection = Depends(get_conn)):
    path = sync.avatar_path(channel_id)
    if not config.ANALYTICS_APPROVED:
        row = conn.execute(f"SELECT thumbnail_url FROM channels WHERE id = ? AND {fresh('refreshed_at')}", (channel_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Refresh required")
        if path.is_file() and sync.now().timestamp() - path.stat().st_mtime >= 86400 * config.METADATA_RETENTION_DAYS:
            raise HTTPException(404, "Refresh avatar")
    if not path.is_file():
        if not config.ANALYTICS_APPROVED and not config.RETENTION_ENABLED:
            raise HTTPException(404, "Source cache paused pending approved retention rollout")
        row = conn.execute("SELECT thumbnail_url FROM channels WHERE id = ?", (channel_id,)).fetchone()
        if not row or not sync.cache_avatar(_avatar_http, channel_id, row["thumbnail_url"]):
            raise HTTPException(404, "No avatar")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=3600"})


@api.post("/channels", status_code=201)
def add_channel(body: ChannelIn, conn: sqlite3.Connection = Depends(get_conn), yt: YouTube = Depends(get_yt)):
    channel_id = youtube_errors(lambda: sync.add_channel(conn, yt, body.input))
    return dict(conn.execute(channel_select() + " WHERE c.id = ?", (channel_id,)).fetchone())


@api.post("/channels/{channel_id}/refresh")
def refresh_channel(channel_id: str, conn: sqlite3.Connection = Depends(get_conn), yt: YouTube = Depends(get_yt)):
    count = youtube_errors(lambda: sync.refresh_channel(conn, yt, channel_id))
    return {"videos": count}


@api.delete("/channels/{channel_id}", status_code=204)
def untrack_channel(channel_id: str, conn: sqlite3.Connection = Depends(get_conn)):
    # Keep the rows so saved board items survive; just stop tracking.
    with db.transaction(conn):
        conn.execute("UPDATE channels SET tracked = 0 WHERE id = ?", (channel_id,))


# --- Videos ------------------------------------------------------------------

@api.get("/videos")
def list_videos(
    sort: str = "newest",
    days: int | None = None,
    channel_id: str | None = None,
    shorts: bool = False,
    min_score: float | None = None,
    q: str | None = None,
    limit: int = 60,
    offset: int = 0,
    conn: sqlite3.Connection = Depends(get_conn),
):
    if not config.ANALYTICS_APPROVED and (sort in ("score", "rising") or min_score is not None):
        raise HTTPException(403, "Advanced analytics disabled pending verified YouTube approval")
    where, params = video_filters(days, channel_id, shorts, min_score, q)
    return video_rows(conn, where, params, sort, min(limit, 200), offset)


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


@api.get("/videos.csv")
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
    if not config.ANALYTICS_APPROVED and (sort in ("score", "rising") or min_score is not None):
        raise HTTPException(403, "Advanced analytics disabled pending verified YouTube approval")
    where, params = video_filters(days, channel_id, shorts, min_score, q)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow([name for name, _ in CSV_COLUMNS])
    for v in video_rows(conn, where, params, sort, -1, 0):  # LIMIT -1: every row
        v["format"] = ("short" if v["is_short"] else "long") if config.ANALYTICS_APPROVED else "unknown"
        v["url"] = f"https://www.youtube.com/watch?v={v['id']}"
        if v["outlier_score"] is not None:
            v["outlier_score"] = round(v["outlier_score"], 2)
        if v["views_per_day"] is not None:
            v["views_per_day"] = round(v["views_per_day"])
        writer.writerow([csv_safe(v[key or name]) for name, key in CSV_COLUMNS])
    filename = f"ytiq-videos-{sync.now():%Y-%m-%d}.csv"
    return Response(out.getvalue(), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@api.get("/videos/{video_id}")
def get_video(video_id: str, conn: sqlite3.Connection = Depends(get_conn)):
    video = video_detail(conn, video_id)
    if video is None:
        raise HTTPException(404, "Video not found")
    return video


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


@api.get("/boards")
def list_boards(conn: sqlite3.Connection = Depends(get_conn)):
    return board_list(conn)


@api.post("/boards", status_code=201)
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


@api.get("/boards/{board_id}")
def get_board(board_id: int, conn: sqlite3.Connection = Depends(get_conn)):
    found = _board(conn, board_id)
    found["items"] = board_items(conn, board_id)
    return found


@api.patch("/boards/{board_id}")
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


@api.delete("/boards/{board_id}", status_code=204)
def delete_board(board_id: int, conn: sqlite3.Connection = Depends(get_conn)):
    with db.transaction(conn):
        conn.execute("DELETE FROM boards WHERE id = ?", (board_id,))


@api.post("/boards/{board_id}/items", status_code=201)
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


@api.patch("/boards/{board_id}/items/{video_id}")
def update_item(board_id: int, video_id: str, body: ItemPatch, conn: sqlite3.Connection = Depends(get_conn)):
    with db.transaction(conn):
        cur = conn.execute("UPDATE board_items SET note = ? WHERE board_id = ? AND video_id = ?", (body.note, board_id, video_id))
    if cur.rowcount == 0:
        raise HTTPException(404, "Item not found")
    return {"ok": True}


@api.delete("/boards/{board_id}/items/{video_id}", status_code=204)
def remove_item(board_id: int, video_id: str, conn: sqlite3.Connection = Depends(get_conn)):
    with db.transaction(conn):
        conn.execute("DELETE FROM board_items WHERE board_id = ? AND video_id = ?", (board_id, video_id))


app.include_router(api)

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
