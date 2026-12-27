# ytiq

A personal YouTube research tool. Track creators in your niche, spot breakout videos, and keep a swipe file.

- **Feed**: latest uploads from the channels you track.
- **Outliers**: videos beating their channel's usual views, plus what is growing fastest right now.
- **Boards**: a swipe file. Save any video, from the feed or any YouTube link, with notes.

## Run it

You need [uv](https://docs.astral.sh/uv/getting-started/installation/). Then one command:

```bash
uvx --from git+https://github.com/owainlewis/ytiq ytiq
```

ytiq opens in your browser and walks you through setup:

1. **Connect YouTube.** Paste a free YouTube Data API key. The screen shows how to get one, and checks the key before saving it.
2. **Turn on Analyze** (optional). Add a [Supadata](https://supadata.ai) key for transcripts and a [Claude](https://console.anthropic.com) key for the breakdown. You can skip this and add them later in Settings.
3. **Add channels.** Paste a few creators from your niche and ytiq pulls their recent videos.

Keys are saved on your computer in `~/.ytiq`, along with your data. Change them any time in Settings (bottom of the sidebar). Run the same command to start ytiq again. To get the latest version, add `--refresh` after `uvx`.

If you prefer, keys can also go in a `.env` file or environment variables (see `.env.example`). A key saved in the app wins over one in `.env`.

## Use it from Claude (MCP)

ytiq has an MCP server, so Claude Code or Claude Desktop can query your data: find outliers and rising videos, look at thumbnails, compare title patterns in wins against the rest, review your own channel, and save ideas to boards. Add it to Claude Code:

```bash
claude mcp add ytiq -- uvx --from git+https://github.com/owainlewis/ytiq ytiq mcp
```

For Claude Desktop, add the same command (`uvx` with args `--from git+https://github.com/owainlewis/ytiq ytiq mcp`) under `mcpServers` in its config.

Then tell Claude which channel is yours ("set my ytiq channel to …") so niche results leave it out. Try the prompts `idea_scan`, `title_study` and `review_my_channel`.

By default the MCP server reads the **local** database (`~/.ytiq`, or `YTIQ_DB_PATH`). It spends no YouTube quota and no API credits, and its data is as fresh as your last refresh in the app. Tools and design: [docs/specs/2026-11-28-mcp-server.md](./docs/specs/2026-11-28-mcp-server.md).

### Use your hosted data

If you run ytiq on Cloud Run (below), your real data lives there. `ytiq pull` copies it to `~/.ytiq/hosted.db`, and `ytiq mcp --hosted` reads that copy:

```bash
gcloud auth application-default login   # once, so Litestream can read the bucket
YTIQ_PROJECT=your-project-id uvx --from git+https://github.com/owainlewis/ytiq ytiq pull
claude mcp add ytiq -- uvx --from git+https://github.com/owainlewis/ytiq ytiq mcp --hosted
```

- Needs [Litestream](https://litestream.io/install/) v0.3.x or v0.5.7+ on your `PATH` (v0.5.0 to v0.5.6 can't read the backups).
- Run `ytiq pull` again whenever you want fresh data. Claude's `status` tool shows when the copy was pulled.
- It never touches your local database, and the copy holds no API keys.
- The copy is read-only for boards: Claude can't create boards or save videos there, because the change would never reach the hosted app. Save those in the hosted app. Setting your channel still works and survives the next pull.
- `YTIQ_PROJECT` can go in `.env`. Other settings: `YTIQ_REPLICA_URL` (or `--replica`), `YTIQ_HOSTED_DB_PATH`, `YTIQ_LITESTREAM`. Design: [docs/specs/2026-11-28-pull-hosted-data.md](./docs/specs/2026-11-28-pull-hosted-data.md).

## Host it on Google Cloud

To run ytiq on Cloud Run behind Google sign-in, see [deploy/README.md](./deploy/README.md).

## How scores work

**Outlier score** = video views ÷ the channel's median views. The median comes from the channel's last 30 videos of the same format (long-form or Shorts) that are at least 7 days old. The median is used because one viral hit would distort an average.

Videos under 7 days old are tagged **early**. Their score is low-biased because they have had less time to collect views.

**Views/day** comes from view-count snapshots taken on each refresh (for videos under 60 days old). **Rising** sorts by views/day relative to channel size, so a small channel's breakout ranks alongside big ones.

## Quota

YouTube gives 10,000 units a day. Refreshing a channel costs 3 units (channel stats + uploads playlist + video stats), so a full refresh of 50 channels is about 150 units. Adding a channel by name, not URL or @handle, uses search and costs 100. Usage shows at the bottom of the sidebar. The app stops at 9,000 (`YTIQ_DAILY_QUOTA`).

Channels refresh when the app starts and when you press refresh in the sidebar. There is no background timer. On startup, channels refreshed in the last `YTIQ_STARTUP_SKIP_HOURS` (default 1) are skipped, so restarts are free. View snapshots are taken on each refresh, so views/day needs at least two refreshes about a day apart.

## Development

```bash
cp .env.example .env             # optional: keys and a local data folder
uv run pytest                    # backend tests
uv run ytiq --reload             # API on :8000

cd web && pnpm install
pnpm dev                         # UI with hot reload on :5173, proxies /api to :8000
pnpm build                       # builds into ytiq/static, served by FastAPI
```

Run the pull request quality checks with `just check` after installing locked dependencies (`uv sync --frozen`, then `pnpm install --frozen-lockfile` in `web/`). The check uses disposable test data and no configured API keys, runs the existing backend tests and frontend lint/build, and does not deploy. The build rewrites `ytiq/static/`; include any intended changes to its tracked bundle. CI also verifies the bundle is current.

Code layout:

- `ytiq/youtube.py`: API client, URL parsing
- `ytiq/sync.py`: fetch, store, score, avatar cache
- `ytiq/app.py`: API, scheduler, serves the built UI
- `ytiq/queries.py`: read queries shared by the API and MCP
- `ytiq/mcp_server.py`: MCP server (`ytiq mcp`); `ytiq/patterns.py`: title and duration features
- `ytiq/pull.py`: `ytiq pull`, copies the hosted database here
- `ytiq/settings.py`: API keys saved from the setup screen
- `web/`: React + TypeScript + Tailwind + shadcn/ui, built into `ytiq/static/`

Data lives in `~/.ytiq/` by default (SQLite database and cached channel avatars). Set `YTIQ_DB_PATH` to move it.

## Blueprint

This section is the contract index for the codebase. Each code folder has its own `README.md` with its interface, invariants and side effects.

### System Overview

ytiq is two parts. The backend is a Python package (FastAPI and SQLite) that calls the YouTube Data API, Supadata and Claude. The web UI is a React single-page app. The UI is built into `ytiq/static/` and the backend serves it, so the shipped tool is one process.

### Subdirectories & System Boundaries

- ytiq: [ytiq/README.md](./ytiq/README.md) - The whole backend: CLI, `/api` routes, MCP server, sync and scoring, settings, SQLite schema, and the YouTube, Supadata and Claude clients.
- deploy: [deploy/README.md](./deploy/README.md) - Cloud Run deploy: container entrypoint, Litestream backup of the SQLite file, Google sign-in (IAP).
- web: [web/README.md](./web/README.md) - Build setup for the web UI. The source is under [web/src](./web/src/README.md).
- `tests/`: backend tests. No contract.
- `docs/specs/`: design specs. No contract.
- `ytiq/static/`: built UI. Build output, no contract.

### Global Invariants

- The UI reaches the backend only through `/api` routes. JSON calls go through the `request` function in `web/src/lib/api.ts`. Two things load straight from a URL: channel avatar images (`/api/channels/{id}/avatar`) and the CSV export link (`/api/videos.csv`).
- `pnpm build` in `web/` writes into `ytiq/static/` and clears it first. The backend route `spa` in `ytiq/app.py` serves those files.
- The three key names are the same on both sides: `youtube_api_key`, `supadata_api_key`, `anthropic_api_key` (`ytiq/settings.py:KEYS`, `web/src/pages/settings.tsx`).
- Without a YouTube key the UI sends every page to `/setup` (`web/src/App.tsx:RequireKey`, fed by `GET /api/status`).
- App data is in one SQLite file at `config.DB_PATH`. Cached avatars are image files in `config.AVATAR_DIR`. A key saved in the app wins over the same key in the environment.
- Every YouTube Data API call is counted in the `quota_usage` table before it is sent. Once the day's count would pass `config.DAILY_QUOTA_LIMIT`, calls are refused.

### Global Side Effects

- Disk: the SQLite database and cached avatars, in `~/.ytiq/` by default.
- Network: YouTube Data API v3, Supadata transcripts, the Anthropic API, and thumbnail and avatar downloads.
- Browser: the UI stores the theme in `localStorage` (`ytiq-theme`) and the sidebar state in a cookie (`sidebar_state`).

### System Verification

- Run: `uv run pytest` for the backend.
- Run: `pnpm build` and `pnpm lint` in `web/` for the UI.
