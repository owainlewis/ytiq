# ytiq

## Overview

The `ytiq` Python package is the whole backend. It is a FastAPI app that tracks
YouTube channels, scores their videos as outliers, keeps boards of saved
videos, and can study a video with Claude. All state lives in one SQLite file.
The app also serves the built web UI from `static/` (build output, no contract).

Module roles:

| File | Role |
| --- | --- |
| `__main__.py` | CLI entry point. Starts uvicorn and opens the browser. |
| `app.py` | FastAPI app, HTTP routes, background refresh, static file serving. |
| `queries.py` | Read queries shared by `app.py` and `mcp_server.py`. No FastAPI. |
| `mcp_server.py` | MCP server over stdio: tools and prompts for Claude. |
| `patterns.py` | Pure title and duration features, and win-rate comparisons. |
| `pull.py` | `ytiq pull`: restores the Cloud Run database's Litestream replica into a local read copy. |
| `config.py` | Paths and limits, read from env vars at import time. |
| `settings.py` | API keys, stored in the `settings` table with env var fallback. |
| `db.py` | SQLite schema, connection setup, transaction helper. |
| `youtube.py` | YouTube Data API v3 client, input parsing, quota tracking. |
| `sync.py` | Pulls channels and videos into SQLite and scores them. |
| `transcripts.py` | Supadata transcript client. |
| `analysis.py` | Claude video analysis client and result models. |

## Interface

### CLI (`__main__.py`)

- `main()`: the `ytiq` script (`pyproject.toml` `[project.scripts]`). Flags:
  `--host` (default `127.0.0.1`), `--port` (default `8000`), `--reload`,
  `--no-browser`. Runs `ytiq.app:app` under uvicorn.
- `ytiq mcp [--hosted]`: runs `mcp_server.run(hosted)`, the MCP server over
  stdio. Prints nothing to stdout, opens no browser, logs to stderr.
  `--hosted` reads `config.HOSTED_DB_PATH` instead of `config.DB_PATH`.
- `ytiq pull [--replica URL]`: runs `pull.pull(pull.replica_url(...))`. Prints
  one summary line, or exits 1 with the `PullError` message.

### HTTP routes (`app.py`)

| Method and path | Handler | Notes |
| --- | --- | --- |
| `GET /api/settings` | `get_settings` | Per key: `set`, masked `preview`, `source`. |
| `PUT /api/settings` | `put_settings` | Body `SettingsIn`. Checks the YouTube and Claude keys, then saves. The Supadata key is saved unchecked. Empty string clears a key. |
| `GET /api/status` | `status` | Key flags, quota used and limit, counts, `refresh_state`. |
| `POST /api/refresh` | `refresh_all` | Starts a background refresh. Returns `started`. |
| `GET /api/channels` | `list_channels` | Tracked channels only. |
| `GET /api/channels/{channel_id}` | `get_channel` | 404 if missing. |
| `GET /api/channels/{channel_id}/avatar` | `channel_avatar` | Serves the cached JPEG. Downloads it if missing. 404 if none. |
| `POST /api/channels` | `add_channel` | Body `ChannelIn`. Returns 201. |
| `POST /api/channels/{channel_id}/refresh` | `refresh_channel` | Returns `{"videos": count}`. |
| `DELETE /api/channels/{channel_id}` | `untrack_channel` | Sets `tracked = 0`. Returns 204. |
| `GET /api/videos` | `list_videos` | Query: `sort`, `days`, `channel_id`, `shorts`, `min_score`, `q`, `limit` (1–200, default 60), `offset` (≥ 0, default 0). Invalid bounds return 422. |
| `GET /api/videos.csv` | `export_videos` | Same filters, no paging, CSV download. |
| `GET /api/videos/{video_id}` | `get_video` | Adds `description`, `snapshots`, `boards`, `analysis`. 404 if missing. |
| `POST /api/videos/{video_id}/analysis` | `analyze_video` | Query `redo`. Returns the stored analysis. |
| `GET /api/boards` | `list_boards` | Adds `item_count` and up to 4 `covers`. |
| `POST /api/boards` | `create_board` | Body `BoardIn`. 201, 400 on empty name, 409 on duplicate name. |
| `GET /api/boards/{board_id}` | `get_board` | Adds `items`. 404 if missing. |
| `PATCH /api/boards/{board_id}` | `update_board` | Body `BoardPatch`. 409 on duplicate name. |
| `DELETE /api/boards/{board_id}` | `delete_board` | Returns 204. |
| `POST /api/boards/{board_id}/items` | `add_item` | Body `ItemIn` (video id or URL). Returns 201. |
| `PATCH /api/boards/{board_id}/items/{video_id}` | `update_item` | Body `ItemPatch`. 404 if missing. |
| `DELETE /api/boards/{board_id}/items/{video_id}` | `remove_item` | Returns 204. |
| `GET /{path:path}` | `spa` | Serves files under `static/`, else `index.html`. 503 if the UI is not built. |

Other public symbols in `app.py`:

- `app`: the FastAPI instance. `app.state.refresh_on_start` turns the startup
  refresh on or off.
- `lifespan(app)`: creates the schema, then starts one refresh if a YouTube key
  is set.
- `run_refresh(older_than)`: starts a refresh thread. Returns `False` if one is
  already running.
- `refresh_state`: dict with `running`, `last_run`, `last_result`.
- Dependencies, made to be overridden in tests: `get_conn`, `get_yt`,
  `get_transcripts`, `get_analyzer`, `get_key_checks`.
- Key checks: `check_youtube_key(conn, key, http)`, `check_anthropic_key(key)`.
- Helpers: `transcript_for`, `settings_out`, `csv_safe`, `youtube_errors`,
  `_board` (404 wrapper over `queries.board`).
- Constants: `CSV_COLUMNS`, `STATIC`. Imports the query helpers below from
  `queries`.
- Request models: `SettingsIn`, `ChannelIn`, `BoardIn`, `BoardPatch`, `ItemIn`,
  `ItemPatch`.

### Shared queries (`queries.py`)

- `CHANNEL_SELECT`, `VIDEO_SELECT`, `SORTS` (`newest`, `score`, `views`,
  `rising`).
- `video_filters(days, channel_id, shorts, min_score, q,
  exclude_channel_id=None, max_score=None)` returns `(where, params)`.
- `video_rows(conn, where, params, sort, limit, offset)`.
- `stored_analysis(conn, video_id)`, `video_detail(conn, video_id)`.
- `board_list(conn)`, `board(conn, board_id)`, `board_items(conn, board_id)`.
- Missing rows return `None`. Callers raise their own errors.

### MCP server (`mcp_server.py`)

- `server`: the `MCPServer`. `run(hosted=False)` serves it over stdio.
- `HOSTED`: set by `run`. When true, `db_path()` is `config.HOSTED_DB_PATH`,
  tools error if that file is missing, and `create_board` and
  `save_to_board` raise `ToolError` (`refuse_if_hosted`). `status` returns
  `source`: `{"kind": "local"}` or `{"kind": "hosted", "pulled_at"}`.
- Tools, read-only: `status`, `search_videos`, `get_video`,
  `view_thumbnails`, `list_channels`, `channel_report`, `find_patterns`,
  `list_boards`, `get_board`. Writes: `create_board`, `save_to_board`,
  `set_my_channel`.
- Prompts: `idea_scan`, `title_study`, `review_my_channel`.
- `thumbnail_http`: the `httpx.Client` for thumbnails, swapped in tests.
- `compact_row(row, my_id)`: the one video shape every tool returns.
- Full contract: `../docs/specs/2026-11-28-mcp-server.md`.

### Pull (`pull.py`)

- `replica_url(arg)`: `arg`, else `YTIQ_REPLICA_URL`, else
  `gcs://$YTIQ_PROJECT-ytiq-db/ytiq.db`. Raises `PullError` if none.
- `pull(replica, out=None, local=None, binary=None)`: restores with
  `litestream restore -o <out>.partial <replica>` (binary from
  `YTIQ_LITESTREAM`, default `litestream`), checks and prepares the file,
  then replaces `out` (default `config.HOSTED_DB_PATH`). Returns `path`,
  `replica`, `channels`, `videos`, `newest_refresh`, `pulled_at`.
- `supported(version)`: Litestream v0.3.x or v0.5.7+.
- `PULLED_AT`: the `settings` row holding when the copy was pulled.
- Full contract: `../docs/specs/2026-11-28-pull-hosted-data.md`.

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
| `HOSTED_DB_PATH` | `YTIQ_HOSTED_DB_PATH` | `hosted.db` next to the database |
| `STARTUP_SKIP_HOURS` | `YTIQ_STARTUP_SKIP_HOURS` | `1` |
| `ANALYSIS_MODEL` | `YTIQ_ANALYSIS_MODEL` | `claude-opus-5-5` |
| `DAILY_QUOTA_LIMIT` | `YTIQ_DAILY_QUOTA` | `9000` |

### Settings (`settings.py`)

- `KEYS`: setting name to env var. `youtube_api_key` to `YOUTUBE_API_KEY`,
  `supadata_api_key` to `SUPADATA_API_KEY`, `anthropic_api_key` to
  `ANTHROPIC_API_KEY`.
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
  `board_items`, `video_transcripts`, `video_analyses`, `settings`,
  `quota_usage`. Indexes `idx_videos_channel_published`,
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
- Constants: `API`, `POLL_SECONDS = 1.0`, `POLL_TIMEOUT = 300.0`.

### Analysis (`analysis.py`)

- `AnalysisError`.
- Models: `Hook` (`spoken`, `visual`, `why_it_works`) and `Analysis`
  (`summary`, `topic`, `angle`, `format`, `main_points`, `hook`).
- `Analyzer(client=None, model=None, http=None, api_key="")` with `check()`,
  `analyze(video, transcript)`, and `thumbnail(url)`.
- `SYSTEM`: the system prompt.

## Invariants

- A key saved in the app wins over the same key in the environment
  (`settings.get`). Only names in `settings.KEYS` can be saved (`settings.put`).
- `put_settings` runs the checks from `get_key_checks` before it saves anything.
  Only `youtube_api_key` and `anthropic_api_key` have a check. A failed check
  saves nothing. `supadata_api_key` and empty values are saved unchecked.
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
- Only one analysis runs per video at a time (`app._analysis_locks`). A stored
  analysis is returned without new calls unless `redo` is true.
- `analyze_video` calls `Analyzer.check()` before it fetches a transcript, so a
  missing Claude key costs no transcript credit.
- A transcript is fetched once per video and stored, even when it is `NULL`
  (`app.transcript_for`). Transcripts and analyses are separate tables so a
  failed Claude call keeps the transcript (`db.SCHEMA`).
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
- The MCP server makes no YouTube, Supadata or Claude calls and spends no
  quota. Its only network call is thumbnails from `i.ytimg.com`, without
  redirects. Its only writes are boards, board items and `my_channel_id`.
  `set_my_channel` accepts tracked channels only and never changes
  `tracked`. Every read tool except `status` errors when there are no
  tracked channels (`mcp_server.require_data`).
- `ytiq pull` never writes `config.DB_PATH`, and refuses when
  `HOSTED_DB_PATH` is the same file. Any failure (restore, integrity check)
  removes the partial file and leaves the previous copy as it was. The copy
  has no API keys (`settings.KEYS` rows are deleted), keeps the previous
  copy's `my_channel_id` when the hosted one has none and the channel is
  tracked, and runs `db.init` so its schema matches this version. The old
  copy's `-wal` and `-shm` files are deleted before the new file replaces it
  (`pull.pull`).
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
  and `add_item` only. `analyze_video` turns `TranscriptError` and
  `AnalysisError` into 502.

## Side Effects

- Disk: creates the database folder and SQLite file at `config.DB_PATH`
  (`db.connect`), with WAL files beside it. Writes avatar JPEGs to
  `config.AVATAR_DIR` through a `.tmp` file and rename (`sync.cache_avatar`).
- `ytiq pull`: runs the `litestream` binary (`version`, then `restore`),
  which reads the replica (for `gcs://`, with Google application default
  credentials). Writes `<HOSTED_DB_PATH>.partial`, then renames it over
  `config.HOSTED_DB_PATH`.
- Database writes: `channels`, `videos`, `video_snapshots` (`sync`, and
  `app.untrack_channel` for `channels.tracked`), `boards`,
  `board_items`, `video_transcripts`, `video_analyses` (`app`), `settings`
  (`settings.put`), `quota_usage` (`YouTube._spend`).
- Network, YouTube Data API v3 at `https://www.googleapis.com/youtube/v3`:
  `search`, `channels`, `playlistItems`, `videos` (`youtube.YouTube`).
- Network, `https://www.youtube.com/shorts/<id>`: a HEAD request to tell
  Shorts from long videos (`YouTube.is_short`).
- Network, Supadata at `https://api.supadata.ai/v1`: `/transcript` and
  `/transcript/{job_id}`. This spends Supadata credits. Job polling can block
  for up to `POLL_TIMEOUT` seconds (`transcripts.Transcripts`).
- Network, Anthropic API: `messages.parse` for each analysis
  (`Analyzer.analyze`) and `models.list` to check a key
  (`app.check_anthropic_key`). This spends Claude tokens.
- Network, image hosts: downloads the video thumbnail (`Analyzer.thumbnail`)
  and the channel avatar (`sync.cache_avatar`). The MCP server downloads
  `https://i.ytimg.com/vi/<id>/mqdefault.jpg` (`mcp_server.view_thumbnails`).
- Threads: `run_refresh` starts a daemon thread. `__main__.main` starts a
  1 second timer that opens the browser, unless `--no-browser` or `--reload`
  is set.
- Environment: `config.py` calls `load_dotenv()` at import time, which loads a
  `.env` file into the process environment.
- Process: `main()` prints the URL and runs the uvicorn server. `app.py` makes
  three shared `httpx.Client` objects at import time.

## Verification

- Run from the repository root: `uv run pytest`
- Tests live in `../tests`.
