# ytiq

## Overview

The `ytiq` Python package is the whole backend. It is a FastAPI app that tracks
YouTube channels, scores their videos as outliers, and keeps boards of saved
videos. Every route needs a signed-in account. It also serves an MCP server at
`/mcp` so Claude can query the data with a token. All state lives in one SQLite
file. The app also serves the built web UI from `static/` (build output, no
contract).

Module roles:

| File | Role |
| --- | --- |
| `__main__.py` | CLI entry point. Starts uvicorn and opens the browser, or adds a user. |
| `app.py` | FastAPI app, HTTP routes, sign-in, the `/mcp` endpoint, background refresh, static file serving. |
| `auth.py` | Users, passwords, web sessions, MCP tokens and the login rate limit. No FastAPI. |
| `queries.py` | Read queries shared by `app.py` and `mcp_server.py`. No FastAPI. |
| `mcp_server.py` | MCP server: tools and prompts for Claude. Served over HTTP by `app.py`. |
| `patterns.py` | Pure title and duration features, and win-rate comparisons. |
| `config.py` | Paths and limits, read from env vars at import time. |
| `settings.py` | API keys, stored in the `settings` table with env var fallback. |
| `db.py` | SQLite schema, connection setup, transaction helper. |
| `youtube.py` | YouTube Data API v3 client, input parsing, quota tracking. |
| `sync.py` | Pulls channels and videos into SQLite and scores them. |
| `transcripts.py` | Supadata transcript client, and the stored-or-fetch helper. |

## Interface

### CLI (`__main__.py`)

- `main()`: the `ytiq` script (`pyproject.toml` `[project.scripts]`). Flags:
  `--host` (default `127.0.0.1`), `--port` (default `8000`), `--reload`,
  `--no-browser`. Runs `ytiq.app:app` under uvicorn.
- `ytiq user add EMAIL`: runs `add_user(email)`. Asks for the password twice
  (`getpass`), creates the schema, then calls `auth.set_user`. Creates the
  account, or sets its password if it exists. Exits with a message when the
  passwords differ or `set_user` raises `ValueError`.

### HTTP routes (`app.py`)

Sign-in routes sit on `app` and need no session:

| Method and path | Handler | Notes |
| --- | --- | --- |
| `POST /api/auth/login` | `login` | Body `LoginIn`. Sets the `ytiq_session` cookie and returns `email`. 401 on a wrong email or password, 429 when `login_limiter` blocks. |
| `POST /api/auth/logout` | `logout` | Ends the session and deletes the cookie. Returns 204. |
| `GET /api/auth/me` | `me` | Returns `email`, or 401 with `detail` and `has_users`. |
| `GET /{path:path}` | `spa` | Serves files under `static/`, else `index.html`. 503 if the UI is not built. |

Every other `/api` route sits on the `api` router, which depends on
`current_user`. Without a valid session it returns 401:

| Method and path | Handler | Notes |
| --- | --- | --- |
| `GET /api/tokens` | `list_tokens` | The user's MCP tokens: `id`, `name`, `prefix`, `created_at`, `last_used_at`. |
| `POST /api/tokens` | `create_token` | Body `TokenIn`. Returns 201 with the full `token`, shown only here. |
| `DELETE /api/tokens/{token_id}` | `delete_token` | Returns 204. 404 if the user has no such token. |
| `GET /api/settings` | `get_settings` | Per key: `set`, masked `preview`, `source`. |
| `PUT /api/settings` | `put_settings` | Body `SettingsIn`. Checks the YouTube key, then saves. The Supadata key is saved unchecked. Empty string clears a key. |
| `GET /api/status` | `status` | `api_key_configured`, `transcripts_configured`, quota used and limit, counts, `refresh_state`. |
| `POST /api/refresh` | `refresh_all` | Starts a background refresh. Returns `started`. |
| `GET /api/channels` | `list_channels` | Tracked channels only. |
| `GET /api/channels/{channel_id}` | `get_channel` | 404 if missing. |
| `GET /api/channels/{channel_id}/avatar` | `channel_avatar` | Serves the cached JPEG. Downloads it if missing. 404 if none. |
| `POST /api/channels` | `add_channel` | Body `ChannelIn`. Returns 201. |
| `POST /api/channels/{channel_id}/refresh` | `refresh_channel` | Returns `{"videos": count}`. |
| `DELETE /api/channels/{channel_id}` | `untrack_channel` | Sets `tracked = 0`. Returns 204. |
| `GET /api/videos` | `list_videos` | Query: `sort`, `days`, `channel_id`, `shorts`, `min_score`, `q`, `limit`, `offset`. |
| `GET /api/videos.csv` | `export_videos` | Same filters, no paging, CSV download. |
| `GET /api/videos/{video_id}` | `get_video` | Adds `description`, `snapshots`, `boards`. 404 if missing. |
| `GET /api/boards` | `list_boards` | Adds `item_count` and up to 4 `covers`. |
| `POST /api/boards` | `create_board` | Body `BoardIn`. 201, 400 on empty name, 409 on duplicate name. |
| `GET /api/boards/{board_id}` | `get_board` | Adds `items`. 404 if missing. |
| `PATCH /api/boards/{board_id}` | `update_board` | Body `BoardPatch`. 409 on duplicate name. |
| `DELETE /api/boards/{board_id}` | `delete_board` | Returns 204. |
| `POST /api/boards/{board_id}/items` | `add_item` | Body `ItemIn` (video id or URL). Returns 201. |
| `PATCH /api/boards/{board_id}/items/{video_id}` | `update_item` | Body `ItemPatch`. 404 if missing. |
| `DELETE /api/boards/{board_id}/items/{video_id}` | `remove_item` | Returns 204. |

The MCP endpoint is not a FastAPI route:

| Method and path | Handler | Notes |
| --- | --- | --- |
| `/mcp` and `/mcp/` | `McpEndpoint` | Needs `Authorization: Bearer ytiq_...`. 401 with `WWW-Authenticate: Bearer` otherwise. Then passes the request to `app.state.mcp_app`. |

Other public symbols in `app.py`:

- `app`: the FastAPI instance, wrapped by `McpEndpoint`.
  `app.state.refresh_on_start` turns the startup refresh on or off.
- `api`: the `APIRouter` (prefix `/api`) for every route that needs a session.
- `McpEndpoint(app)`: ASGI middleware. Sends `/mcp` to the MCP app after a
  token check (`auth.token_user`), and everything else to FastAPI.
- `build_mcp_app()`: the MCP server's streamable HTTP app at `/mcp`,
  stateless, with JSON responses and DNS rebinding protection off.
- `lifespan(app)`: creates the schema, adds the default account
  (`auth.ensure_default_user`), and starts one refresh if a YouTube key is
  set. Then builds `app.state.mcp_app` and runs the MCP session manager until
  shutdown.
- `run_refresh(older_than)`: starts a refresh thread. Returns `False` if one is
  already running.
- `refresh_state`: dict with `running`, `last_run`, `last_result`.
- Dependencies, made to be overridden in tests: `get_conn`, `get_yt`,
  `get_key_checks`, `current_user`.
- `current_user(request, conn)`: the user for the `ytiq_session` cookie, or
  401 "Sign in to ytiq.".
- `login_limiter`: the shared `auth.LoginLimiter`.
- Key check: `check_youtube_key(conn, key, http)`.
- Helpers: `settings_out`, `csv_safe`, `youtube_errors`, `is_https`, `_board`
  (404 wrapper over `queries.board`).
- Constants: `SESSION_COOKIE` (`ytiq_session`), `CSV_COLUMNS`, `STATIC`.
  Imports the query helpers below from `queries`.
- Request models: `LoginIn`, `TokenIn`, `SettingsIn`, `ChannelIn`, `BoardIn`,
  `BoardPatch`, `ItemIn`, `ItemPatch`.

### Accounts (`auth.py`)

- Passwords: `hash_password(password)` (scrypt), `verify_password(password,
  stored)`.
- Users: `has_users(conn)`, `set_user(conn, email, password)` (create, or set
  the password; raises `ValueError` without an `@` or under `MIN_PASSWORD`
  characters), `ensure_default_user(conn)` (account from `YTIQ_ADMIN_EMAIL`
  and `YTIQ_ADMIN_PASSWORD`), `check_login(conn, email, password)`.
- Sessions: `create_session(conn, user_id)`, `session_user(conn, token)`,
  `end_session(conn, token)`.
- MCP tokens: `create_token(conn, user_id, name)`, `token_row(conn, token_id)`,
  `list_tokens(conn, user_id)`, `delete_token(conn, user_id, token_id)`,
  `token_user(conn, token)`.
- `LoginLimiter(per_email=10, window=15 * 60, clock=time.monotonic)` with
  `try_attempt(email)` and `succeeded(email)`.
- Constants: `SESSION_DAYS = 30`, `MIN_PASSWORD = 12`, `TOKEN_PREFIX = "ytiq_"`.

### Shared queries (`queries.py`)

- `CHANNEL_SELECT`, `VIDEO_SELECT`, `SORTS` (`newest`, `score`, `views`,
  `rising`).
- `video_filters(days, channel_id, shorts, min_score, q,
  exclude_channel_id=None, max_score=None)` returns `(where, params)`.
- `video_rows(conn, where, params, sort, limit, offset)`.
- `video_detail(conn, video_id)`.
- `board_list(conn)`, `board(conn, board_id)`, `board_items(conn, board_id)`.
- Missing rows return `None`. Callers raise their own errors.

### MCP server (`mcp_server.py`)

- `server`: the `MCPServer`. `app.py` serves it over HTTP at `/mcp`. It reads
  `config.DB_PATH` (`connection`).
- Tools, read-only: `status` (`counts` with `transcripts`, `refreshed`,
  `my_channel`), `search_videos`, `get_video` (adds `description`,
  `snapshots`, `boards`, `transcript_status`), `view_thumbnails`,
  `list_channels`, `channel_report`, `find_patterns`, `list_boards`,
  `get_board`. Fetch: `get_transcript` (`status`, `fetched_now`,
  `transcript`). Writes: `create_board`, `save_to_board`, `set_my_channel`.
- Prompts: `idea_scan`, `title_study`, `review_my_channel`.
- `thumbnail_http`, `transcripts_http`: the `httpx.Client` objects for
  thumbnails and Supadata, swapped in tests.
- `compact_row(row, my_id)`: the one video shape every tool returns.
- Full contract: `../docs/specs/2026-11-28-mcp-server.md` and
  `../docs/specs/2026-11-29-hosted-mcp-and-login.md`.

### Patterns (`patterns.py`)

- Title flags in `TITLE_FLAGS`, plus `title_length` and `duration_bucket`.
- `Video(channel_id, title, duration_seconds, win)`.
- `compare(videos, has)`, `features(videos, long_form)`, `wilson(wins, count)`.
- Constants: `MIN_COUNT = 10`, `MIN_PER_CHANNEL = 3`.

### Config (`config.py`)

| Name | Env var | Default |
| --- | --- | --- |
| `DB_PATH` | `YTIQ_DB_PATH` | `~/.ytiq/ytiq.db` |
| `AVATAR_DIR` | `YTIQ_AVATAR_DIR` | `avatars` next to the database |
| `STARTUP_SKIP_HOURS` | `YTIQ_STARTUP_SKIP_HOURS` | `1` |
| `DAILY_QUOTA_LIMIT` | `YTIQ_DAILY_QUOTA` | `9000` |

### Settings (`settings.py`)

- `KEYS`: setting name to env var. `youtube_api_key` to `YOUTUBE_API_KEY`,
  `supadata_api_key` to `SUPADATA_API_KEY`.
- `get(conn, name)`: saved value, else the env var, else `""`.
- `source(conn, name)`: `"app"`, `"env"`, or `None`.
- `put(conn, name, value)`: upsert and commit. Raises `KeyError` for a name not
  in `KEYS`.
- `mask(value)`: short preview that hides most of the key.
- `get_my_channel(conn)`, `set_my_channel(conn, channel_id)`: the creator's
  own channel, stored as the `my_channel_id` row. Not in `KEYS`, no env
  fallback. Empty string clears it.

### Database (`db.py`)

- `SCHEMA`: tables `channels`, `videos`, `video_snapshots`, `boards`,
  `board_items`, `video_transcripts`, `users`, `sessions`, `api_tokens`,
  `settings`, `quota_usage`. Indexes `idx_videos_channel_published`,
  `idx_videos_published`, `idx_videos_score`.
- `connect(path=None)`: opens SQLite with `sqlite3.Row` rows, foreign keys on,
  WAL journal mode, `check_same_thread=False`, 30 second timeout.
- `init(conn)`: runs `SCHEMA` and commits.
- `transaction(conn)`: context manager. Commits on success, rolls back and
  re-raises on error.

### YouTube client (`youtube.py`)

- `YouTubeError`, `QuotaExceeded(YouTubeError)`.
- `Ref(kind, value)`: `kind` is `video`, `channel_id`, `handle`, `username`, or
  `search`.
- `parse_ref(text)`: turns a URL, handle, id, or free text into a `Ref`.
- `parse_duration(iso)`: ISO 8601 duration to seconds. Returns `0` for bad input.
- `best_thumbnail(thumbnails)`: URL of the largest size present, or `None`.
- `YouTube(conn, api_key=None, http=None)` with methods `quota_day()`,
  `quota_used()`, `channel(ref)`, `channels_by_ids(ids)`,
  `recent_upload_ids(uploads_playlist_id, limit=50)`, `videos(ids)`,
  `is_short(video_id, duration_seconds)`.

### Sync and scoring (`sync.py`)

- Time helpers: `now()`, `ts(dt)`, `parse_ts(s)`, format `TS`.
- Channels: `upsert_channel(conn, item, tracked=None)`,
  `add_channel(conn, yt, text)`,
  `refresh_channel(conn, yt, channel_id, channel_item=None)`,
  `refresh_due(conn, yt, older_than)`.
- Avatars: `avatar_path(channel_id)`, `cache_avatar(http, channel_id, url)`.
- Videos: `store_videos(conn, yt, items)`,
  `velocity(conn, video_id, views, published, at)`,
  `baseline_median(conn, channel_id, is_short)`,
  `score_channel(conn, channel_id)`, `save_video(conn, yt, text)`.
- Constants: `BASELINE_MIN_AGE_DAYS = 7`, `BASELINE_SIZE = 30`,
  `SNAPSHOT_MAX_AGE_DAYS = 60`, `SNAPSHOT_MIN_GAP` (1 hour),
  `VELOCITY_WINDOW` (20 hours).

### Transcripts (`transcripts.py`)

- `TranscriptError`.
- `Transcripts(api_key="", http=None, sleep=time.sleep)` with
  `get(video_id)`: plain text, or `None` when the video has no transcript.
  Raises `TranscriptError` when there is no key.
- `stored_or_fetch(conn, transcripts, video_id)`: the stored transcript, or
  fetch and store it. Returns `(content, fetched_now)`.
- Constants: `API`, `POLL_SECONDS = 1.0`, `POLL_TIMEOUT = 300.0`.

## Invariants

- A key saved in the app wins over the same key in the environment
  (`settings.get`). Only names in `settings.KEYS` can be saved (`settings.put`).
- `put_settings` runs the checks from `get_key_checks` before it saves anything.
  Only `youtube_api_key` has a check. A failed check saves nothing. `supadata_api_key` and empty values are saved unchecked.
- Every YouTube API call spends quota first (`YouTube._get` calls
  `YouTube._spend`). The spend is one atomic SQL statement. It raises
  `QuotaExceeded` when adding to the day's row would pass
  `config.DAILY_QUOTA_LIMIT`. The first spend of a day inserts the row and is
  not checked against the limit. The quota day is the Pacific date
  (`YouTube.quota_day`).
- A channel lookup of kind `search` costs 100 units. All other calls cost 1
  (`YouTube.channel`, `YouTube._get`).
- Only one background refresh runs at a time (`app._refresh_lock`). Refresh
  runs once at startup and then only on request. There is no timer
  (`app.lifespan`).
- `refresh_due` stops at the first error whose text contains "quota".
- A transcript is fetched once per video and stored, even when it is `NULL`.
  Only one fetch per video runs at a time (`transcripts.stored_or_fetch`).
- Every `/api` route except `/api/auth/login`, `/api/auth/logout` and
  `/api/auth/me` needs a valid session (`app.api`, `app.current_user`). `spa`
  needs none.
- Passwords are stored as scrypt hashes. Session tokens and MCP tokens are
  stored as SHA-256 hashes only (`auth._digest`). The full MCP token is
  returned once, by `create_token`. MCP tokens start with `ytiq_`, and the
  stored `prefix` is the first 12 characters.
- A login for an unknown email still checks a dummy hash, so it takes as long
  as a wrong password (`auth.check_login`).
- A session lasts `SESSION_DAYS`. Expired sessions are deleted when a new one
  is created (`auth.create_session`). The cookie is `httponly`,
  `samesite="lax"`, and `secure` when the request is HTTPS or
  `x-forwarded-proto` is `https` (`app.login`, `app.is_https`).
- `login` returns 429 once one email has 10 attempts within 15 minutes. Each
  attempt is counted before the password is checked; a good password clears
  the count. The count is in memory and is not by IP address
  (`auth.LoginLimiter`). At most 4 scrypt hashes run at once
  (`auth._scrypt_slots`).
- `set_user` deletes the account's sessions, so a new password signs out
  every browser. MCP tokens are kept.
- Every response carries `X-Frame-Options: DENY` and
  `Content-Security-Policy: frame-ancestors 'none'` (`app.no_framing`).
- `ensure_default_user` does nothing unless both `YTIQ_ADMIN_EMAIL` and
  `YTIQ_ADMIN_PASSWORD` are set. When the stored password does not match the
  env var, it resets it.
- A user can list and delete only their own tokens (`auth.list_tokens`,
  `auth.delete_token`). `token_user` sets `last_used_at` on each use. A blank
  token name becomes `Claude`.
- `/mcp` runs only after `McpEndpoint` finds a valid `ytiq_` bearer token.
  The MCP app is rebuilt in each `lifespan`, because its session manager can
  run only once.
- Timestamps written by `sync` are UTC strings in the `sync.TS` format
  (`%Y-%m-%dT%H:%M:%SZ`).
- Outlier score is views divided by the channel median for the same format
  (long or Short). The median uses up to `BASELINE_SIZE` videos that are at
  least `BASELINE_MIN_AGE_DAYS` old, and needs at least 3 of them. Otherwise
  the score is `NULL` (`sync.baseline_median`, `sync.score_channel`).
  `channels.median_views` holds the long-form median only.
- `is_short` is decided once, when a video is first stored. Later refreshes
  keep the stored value (`sync.store_videos`).
- Live streams and scheduled premieres are not stored (`sync.store_videos`).
- A snapshot is written only for videos under `SNAPSHOT_MAX_AGE_DAYS` old, and
  at most one per `SNAPSHOT_MIN_GAP` per video (`sync.store_videos`).
- Untracking a channel keeps its rows, so saved board items survive
  (`app.untrack_channel`). A channel first seen through a saved video is stored
  with `tracked = 0` (`sync.save_video`).
- The MCP server makes no YouTube calls and spends no quota. Its network
  calls are thumbnails from `i.ytimg.com`, without redirects, and Supadata
  from `get_transcript`, once per video. Its only writes are boards, board
  items, `my_channel_id` and `video_transcripts`. `set_my_channel` accepts
  tracked channels only and never changes `tracked`. Every read tool except
  `status` errors when there are no tracked channels
  (`mcp_server.require_data`). `get_transcript` errors on a video ytiq has not
  stored, and turns `TranscriptError` into `ToolError`.
- `list_videos` passes `min(limit, 200)`, so `limit` has an upper bound of 200
  and no lower bound. An unknown `sort` falls back to `newest`
  (`queries.video_rows`). Without `channel_id`, only tracked channels are
  listed (`queries.video_filters`).
- CSV cells that start with `=`, `+`, `-`, `@`, tab, or carriage return get a
  leading `'` (`app.csv_safe`).
- `spa` serves a file only when it resolves inside `STATIC`. Paths that start
  with `api/` return 404.
- Foreign keys are on for every connection, and child rows cascade on delete
  (`db.connect`, `db.SCHEMA`). Board names are unique. A board item is unique
  per `(board_id, video_id)`.
- Error mapping in `app.py`: `youtube_errors` turns `QuotaExceeded` into 429
  and other `YouTubeError` into 400. It wraps `add_channel`, `refresh_channel`
  and `add_item` only.

## Side Effects

- Disk: creates the database folder and SQLite file at `config.DB_PATH`
  (`db.connect`), with WAL files beside it. Writes avatar JPEGs to
  `config.AVATAR_DIR` through a `.tmp` file and rename (`sync.cache_avatar`).
- Database writes: `channels`, `videos`, `video_snapshots` (`sync`, and
  `app.untrack_channel` for `channels.tracked`), `boards`, `board_items`
  (`app`, `mcp_server`), `video_transcripts`
  (`transcripts.stored_or_fetch`), `users`, `sessions`, `api_tokens`
  (`auth`), `settings` (`settings.put`, `settings.set_my_channel`),
  `quota_usage` (`YouTube._spend`).
- Cookies: `login` sets `ytiq_session`. `logout` deletes it.
- Network, YouTube Data API v3 at `https://www.googleapis.com/youtube/v3`:
  `search`, `channels`, `playlistItems`, `videos` (`youtube.YouTube`).
- Network, `https://www.youtube.com/shorts/<id>`: a HEAD request to tell
  Shorts from long videos (`YouTube.is_short`).
- Network, Supadata at `https://api.supadata.ai/v1`: `/transcript` and
  `/transcript/{job_id}`, only from the MCP `get_transcript` tool. This spends
  Supadata credits. Job polling can block for up to `POLL_TIMEOUT` seconds
  (`transcripts.Transcripts`).
- Network, image hosts: downloads the channel avatar (`sync.cache_avatar`).
  The MCP server downloads
  `https://i.ytimg.com/vi/<id>/mqdefault.jpg` (`mcp_server.view_thumbnails`).
- Threads: `run_refresh` starts a daemon thread. `__main__.main` starts a
  1 second timer that opens the browser, unless `--no-browser` or `--reload`
  is set.
- Environment: `config.py` calls `load_dotenv()` at import time, which loads a
  `.env` file into the process environment.
- Environment: `auth.ensure_default_user` reads `YTIQ_ADMIN_EMAIL` and
  `YTIQ_ADMIN_PASSWORD` at startup.
- Process: `main()` prints the URL and runs the uvicorn server.
  `ytiq user add` reads the password from the terminal. `app.py` makes one
  shared `httpx.Client` (`_avatar_http`) and `mcp_server.py` makes two
  (`thumbnail_http`, `transcripts_http`) at import time.

## Verification

- Run from the repository root: `uv run pytest`
- Tests live in `../tests`.
