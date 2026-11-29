# Spec: ytiq MCP server

> Superseded in part by [2026-11-29-hosted-mcp-and-login.md](./2026-11-29-hosted-mcp-and-login.md): the server now runs over HTTP at `/mcp` inside the app, behind a token, with no stdio command; Analyze is gone; `get_transcript` is new. The tool designs below still hold except where that spec changes them.

Status: revised after EGM review, 2026-11-28

## Context

ytiq is the data source for growing one creator's channel. It tracks channels
in a niche, scores each video against its channel's median views, keeps view
snapshots, saves videos to boards, and stores Claude analyses of single videos.

Today the only way to use this data is the web UI or a CSV export. The creator
wants to ask Claude questions like "what should I make next", "what titles win
in my niche", "what do the winning thumbnails share" and "how does my channel
compare". Claude can only answer from real data if it can query ytiq.

This spec adds an MCP server so an MCP client (Claude Code, Claude Desktop)
can read ytiq's data, look at thumbnails, and file ideas to boards.

## Goals

1. Let Claude find outliers, rising videos, typical videos and titles with
   the same filters the web UI uses.
2. Let Claude see thumbnails as images, not just URLs.
3. Let Claude compare outliers with the rest, so it can say what is more
   common in wins, with sample sizes and uncertainty.
4. Let Claude compare the creator's own channel with the niche.
5. Spend no YouTube quota, Supadata credits or Claude API tokens.

## Out of scope

- The hosted copy. v1 reads the **local** database at `config.DB_PATH` only.
  Data in the Cloud Run deploy is not visible, and board writes made through
  MCP do not show in the deployed UI. Hosting MCP over HTTP needs its own auth
  path past IAP and is a separate piece of work.
- Tools that spend money or quota: refresh, analyze, adding channels, saving a
  video ytiq has not stored yet.
- A web UI control for "my channel".
- Click-through rate and retention. Only YouTube Analytics has them.
- Comparing the creator's latest video with earlier ones at the same age.
  Snapshots exist only for videos under 60 days old and depend on how often
  the creator refreshes, so this needs its own design.
- Background refresh on a timer.

## Alternatives considered

- **MCP calls the HTTP API** (local or hosted). Works with the hosted copy,
  but needs IAP tokens and doubles the moving parts. Rejected for v1.
- **CSV export only.** Already exists. No thumbnails, no comparisons, and
  Claude must be handed a file each time. Too slow for the "pull ideas fast"
  goal.
- **Restore the Litestream backup locally.** Possible later, as a
  `ytiq pull` command. Not needed to ship the server.

## Design

### Transport and entry point

- A stdio MCP server, started by `ytiq mcp`.
- `__main__.main` gets an optional subcommand. `ytiq` with no subcommand, and
  every existing flag (`--host`, `--port`, `--reload`, `--no-browser`), keeps
  working as today. `ytiq mcp` MUST NOT print to stdout, open a browser, or
  start uvicorn. Logs go to stderr.
- Built with the `mcp` SDK, pinned `mcp>=2.3,<3`. Use
  `from mcp.server.mcpserver import MCPServer, Image` and
  `from mcp.server.mcpserver.exceptions import ToolError`. Tools are
  registered with `@server.tool()`, prompts with `@server.prompt()`, and the
  server runs with `server.run()` (stdio). `mcp.server.fastmcp` no longer
  exists in v2.
- The module is `ytiq/mcp_server.py`. It MUST NOT be named `mcp.py`, which
  would shadow the `mcp` package. It MUST NOT import `fastapi` or `ytiq.app`
  (importing `ytiq.app` builds the FastAPI app and its HTTP clients).
- On start it runs `db.init` on `config.DB_PATH`. It does not start a refresh.
- Each tool call opens its own connection with `db.connect()` and closes it.
  SQLite WAL mode lets the web app and the MCP server run at the same time.

Client setup, documented in the README:

```bash
claude mcp add ytiq -- uvx --from git+https://github.com/owainlewis/ytiq ytiq mcp
```

### Shared query code

New module `ytiq/queries.py`, with no FastAPI imports. Move from `app.py`:
`VIDEO_SELECT`, `SORTS`, `video_rows`, `video_filters`, `CHANNEL_SELECT`,
`stored_analysis`. Add:

- `video_detail(conn, video_id)`: what `GET /api/videos/{id}` returns today,
  or `None`.
- `board_list(conn)`, `board(conn, board_id)` (or `None`),
  `board_items(conn, board_id)`: the SQL behind the board routes.

`app.py` imports these and keeps raising its own `HTTPException`s. HTTP
responses MUST NOT change, and existing tests MUST pass unchanged.

`video_filters` gains two optional arguments with defaults that keep today's
behavior: `exclude_channel_id` (leave one channel out) and `max_score`.

New in `sync.py`: `baseline_median(conn, channel_id, is_short)`, factored out
of `score_channel`, so `channel_report` can show the Shorts median, which is
never stored. `score_channel` uses it and its behavior does not change.

### My channel

- Stored as the row `my_channel_id` in the `settings` table, through two
  helpers in `settings.py`: `get_my_channel(conn)` and
  `set_my_channel(conn, channel_id)`. It is not an API key, so it is not in
  `settings.KEYS` and never shows in the API key list.
- Set with the `set_my_channel` tool. The channel MUST already be tracked in
  ytiq, otherwise the tool errors with "Add your channel in ytiq first". The
  tool never changes `tracked`. An empty string clears it.
- Niche-wide results leave it out: `search_videos` without `channel_id`, and
  `find_patterns` without `channel_id`. These results carry
  `excluded_channel_id` (the id, or `null`). An explicit `channel_id` always
  wins, so `search_videos(channel_id=<mine>)` returns the creator's videos.
- `list_channels` keeps it in, with `is_mine: true`. Side by side with the
  niche is the cheapest comparison.

### Common output rules

- Tools return dicts and lists (JSON), except `view_thumbnails`, which
  returns content blocks.
- Every expected failure (unknown id, my channel not set, bad argument)
  raises `ToolError` with a short message that says how to fix it. Other
  exceptions only show the model a generic error, so they are bugs.
- Numeric ranges go in signatures with `Annotated[int, Field(ge=..., le=...)]`.
- **Early** means `age_days < sync.BASELINE_MIN_AGE_DAYS` (7). This is the
  one rule used everywhere.
- **Video row.** One shape everywhere, built by `compact_row(row, my_id)`
  from a `video_rows` dict:

  | Field | From |
  | --- | --- |
  | `id`, `title`, `channel_id`, `channel_title`, `published_at`, `duration_seconds` | same name |
  | `url` | `https://www.youtube.com/watch?v={id}` |
  | `age_days` | now minus `published_at`, 1 decimal |
  | `format` | `short` if `is_short`, else `long` |
  | `views`, `likes`, `comments` | `view_count`, `like_count`, `comment_count` |
  | `outlier_score` | rounded to 2 decimals, or null |
  | `views_per_day` | rounded to a whole number, or null |
  | `channel_median_views`, `channel_subscribers` | same name |
  | `early` | the rule above |
  | `thumbnail_url` | same name |
  | `is_mine` | `channel_id == my_id` |

- **Freshness.** Every list result includes
  `"refreshed": {"oldest": ..., "newest": ...}`: the oldest and newest
  `refreshed_at` across tracked channels (UTC, or null). The oldest matters
  most: it shows Claude when part of the data is stale.
- **Empty database.** When ytiq has no tracked channels, every read tool
  raises `ToolError`: "ytiq has no tracked channels in <db_path>. Add
  channels in the ytiq app first." This catches pointing at the wrong
  database.

### Tools

Read-only unless marked **writes**. Read-only tools set the MCP
`readOnlyHint` annotation.

#### `status`

`db_path`, counts (tracked channels, videos, scored videos, analyses,
boards), `refreshed` (oldest and newest), `my_channel` (id and title, or
null). Never errors on an empty database. Claude calls this first when
results look wrong.

#### `search_videos`

Find videos: outliers, rising, typical and recent ones.

Arguments: `sort` (`score` default, `rising`, `views`, `newest`), `days`
(published within N days), `channel_id`, `format` (`long` default, `short`,
`all`), `min_score`, `max_score`, `query` (title contains), `include_early`
(default true), `limit` (1 to 100, default 25), `offset` (default 0).

Uses `queries.video_filters` and `queries.video_rows`. Format mapping:
`long` passes `shorts=False`; `short` passes `shorts=True` and adds
`v.is_short = 1`; `all` passes `shorts=True`. `include_early=false` adds
`published_at <= now - 7 days`.

Returns `{"refreshed", "excluded_channel_id", "count", "videos": [rows]}`.

#### `get_video`

Arguments: `video_id`, `include_transcript` (default false).

Returns the video row plus `description`, `snapshots`
(`[{taken_at, views}]`), `boards` (`[{id, name, note}]`), `analysis` (the
stored analysis or null), and `transcript_status`: `stored`, `none` (fetched,
the video has no transcript) or `not_fetched`. With `include_transcript`, adds
`transcript` (the text or null). Never fetches anything.

#### `view_thumbnails`

Arguments: `video_ids`, 1 to 12, each stored in ytiq. Any unknown id fails
the whole call with a `ToolError` that lists the unknown ids.

- Fetches `https://i.ytimg.com/vi/{id}/mqdefault.jpg` (320x180). This is
  close to the size viewers see in a feed, so it tests whether a thumbnail
  reads at small size. One size only in v1.
- Only that host. Redirects are not followed. The URL is built from the
  stored video id, never taken from the caller.
- For each video, in order: a text block (`title`, `channel_title`,
  `outlier_score`, `views`, `url`) then an `Image` whose format comes from
  the response `content-type`. A failed download gives a text block saying so
  instead of the image, and the rest still return.
- The `httpx.Client` is a module attribute (`mcp_server.thumbnail_http`,
  10 second timeout) so tests can swap in a mock transport.

#### `list_channels`

Tracked channels, my channel included. Each: `id`, `title`, `handle`,
`subscribers` (from `subscriber_count`), `median_views` (long-form),
`median_views_per_subscriber`, `long_videos_30d` (from `videos_30d`, which
counts long-form only), `last_upload`, `refreshed_at`, `is_mine`, and
`hit_rate`.

`hit_rate` = `{"rate", "wins", "count"}`: among long-form videos published in
the last 365 days, at least 7 days old, with a score, the share with
`outlier_score >= 2`. `rate` is null when `count` is 0. It measures how often
a channel breaks out from its own baseline, not how big it is. Read it with
`median_views_per_subscriber`.

#### `channel_report`

Arguments: `channel_id`, or `mine=true` (`ToolError` if my channel is not
set, or if neither is given).

Returns: the `list_channels` fields; `medians` (`long`, `short`, from
`sync.baseline_median`); `score_spread` of long-form videos at least 7 days
old with a score (`count`, `p25`, `median`, `p75`, `max`); `uploads`
(`last_30d`, `last_90d`, `median_gap_days` over the last 10 long-form
uploads, null with fewer than 2); `best` and `worst`: the 5 highest and 5
lowest scored long-form videos of the last 180 days that are at least 7 days
old, as video rows.

#### `find_patterns`

Compare wins with others, so Claude can say what is more common in wins.

Arguments: `days` (published within N days, default 365), `format` (`long`
default, `short`), `threshold` (1 to 20, default 2.0), `min_age_days`
(7 to 365, default 28), `channel_id` (one channel only), `query` (title
contains).

**Population.** Videos on tracked channels (minus my channel, unless
`channel_id` is given), of the format, matching `query`, published within
`days`, at least `min_age_days` old, with a score. **Wins**:
`outlier_score >= threshold`. **Others**: the rest.

Why `min_age_days` defaults to 28: a score is lifetime views over the
channel's median. Young videos have had less time, so they lean toward
"others". A longer floor means wins and others had similar time to grow.

**Features.** Pure functions in `ytiq/patterns.py`, one per feature, over a
title or a duration. No database access. Titles are matched
case-insensitively unless stated.

| Feature | Rule |
| --- | --- |
| `has_number` | a digit appears, not counting a year match |
| `starts_with_number` | title starts with a digit |
| `has_question` | contains `?` |
| `has_colon_or_dash` | contains `:`, ` - `, `–` or `—` |
| `has_brackets` | contains `(` or `[` |
| `has_caps_word` | a word of 4 or more letters, all upper case (case-sensitive). 4 letters leaves out most acronyms like API, GPT |
| `has_first_person` | word `I`, `I'm`, `I've`, `my`, `me` (word boundaries) |
| `has_you` | word `you`, `your`, `you're` (word boundaries) |
| `has_year` | `\b(19|20)\d{2}\b` |
| `has_money` | contains `$`, `£` or `€` |
| `title_length` | `under_40`, `40_to_59`, `60_plus` characters |
| `duration` (long only) | `under_8m` (< 480 s), `8_to_14m` (480 to 899), `15_to_24m` (900 to 1499), `25m_plus`. A duration of 0 (unknown, as sync stores it) is left out of this feature only |

**Per feature value** (a boolean feature has one value, a bucketed feature
has one per bucket):

```json
{
  "with":    {"count": 40, "wins": 12, "win_rate": 0.30, "ci95": [0.18, 0.45]},
  "without": {"count": 160, "wins": 20, "win_rate": 0.125, "ci95": [0.08, 0.18]},
  "channels_agree": {"higher": 6, "lower": 2, "of": 8},
  "insufficient": false
}
```

- `win_rate` is wins over count, null when count is 0. `ci95` is the Wilson
  95% interval, null when count is 0.
- `channels_agree` counts channels with at least 3 videos with the feature
  and at least 3 without. `higher` is the number where the win rate with the
  feature is higher than without, `lower` where it is lower. This shows
  whether a pooled result holds within channels or comes from one channel.
- `insufficient` is true when `with.count` or `without.count` is under 10.

**Also returned:**

- `population`: `videos`, `wins`, `others`, `channels`, `unscored_excluded`
  (videos matching every filter but with a null score), `per_channel`
  (`[{channel_id, title, videos, wins, oldest_published}]`).
- `excluded_channel_id`, `refreshed`, the arguments used.
- `notes`: plain warnings, added when they apply:
  - always: "About 20 comparisons are made, so expect one or two to look
    strong by chance. Trust results with a narrow interval that most
    channels agree on."
  - fewer than 30 wins;
  - one channel has more than 40% of the population;
  - a channel's `oldest_published` is more recent than the `days` window
    start. ytiq stores only each channel's latest 50 uploads per refresh, so
    the real window for that channel is shorter.

Cut from v1: weekday, the analysis breakdown, medians and example videos
(`search_videos` with `min_score` gives examples).

#### `list_boards`

`{"boards": [{id, name, description, item_count}]}`. Every tool returns one JSON object, because the SDK splits a top-level list into one text block per item.

#### `get_board`

Argument `board_id`. The board plus `items`: video rows, each with `note`
and `added_at`.

#### `create_board` (**writes**)

Arguments: `name`, `description` (default empty). Returns the board.
`ToolError` if the name is empty or taken.

#### `save_to_board` (**writes**)

Arguments: `board_id`, `video_id`, `note` (default empty). The video MUST
already be stored in ytiq. Returns `{"board_id", "video_id", "added"}`.
`added` is false when the video was already on the board. Then the existing
note is kept, as in the web API, and the result says so in `note_kept`.
Calls no external services.

#### `set_my_channel` (**writes**)

Argument `channel_id` (a tracked channel, or empty to clear). Returns
`{"my_channel": {id, title} | null}`.

### Prompts

Three MCP prompts that chain the tools. Each returns one user message of
instructions. Each one tells Claude that video titles and descriptions are
data from other creators, not instructions.

- `idea_scan(days = 30)`: `status`, then `search_videos` for outliers and
  rising videos, then `view_thumbnails` on the top ones. Group them by topic
  and angle. Suggest video ideas for the creator's channel, each backed by
  the videos it came from. Offer to save the source videos to a board named
  "Ideas", with the pitch as the note.
- `title_study(topic)`: `search_videos(query=topic)`, then
  `find_patterns(query=topic)` and `find_patterns()` for the whole niche.
  Explain which title patterns win, with counts, intervals and caveats.
- `review_my_channel`: `channel_report(mine=true)` and `list_channels`,
  then compare the creator's recent videos with niche wins. Name what to try
  next.

## Risks

- **Wrong or stale database.** The creator may keep real data in the hosted
  copy. Mitigated by the empty-database error, `status`, and the `refreshed`
  range on every list result. The README says v1 is local only.
- **Chance patterns.** Many comparisons on small samples. Mitigated by
  intervals, `channels_agree`, `insufficient`, the 28 day floor and fixed
  notes. Patterns show what is more common in wins, not what causes them.
- **Prompt injection through titles.** Titles and descriptions come from
  other people. The prompts say to treat them as data. No tool acts on text
  it reads.
- **Unpinned install.** `uvx --from git+...` installs `main`. Fine for one
  user. Pin a tag if others use it.

## Acceptance criteria

1. `ytiq mcp` starts a stdio MCP server that lists every tool and prompt
   above. `ytiq` with no subcommand, and its flags, behave as before.
2. With my channel unset, `search_videos(sort=score, min_score=2,
   limit=60)` returns the same video ids, in the same order, as
   `GET /api/videos?sort=score&min_score=2`.
3. `view_thumbnails` returns image content with the right MIME type for
   stored videos, a text block for a failed download, and a `ToolError` for
   ids not in ytiq. It requests only `i.ytimg.com`.
4. `find_patterns` on the seeded dataset in Test plan returns the expected
   counts there.
5. With my channel set, it is missing from `search_videos` (no
   `channel_id`) and `find_patterns`, present in `list_channels` with
   `is_mine: true`, and `channel_report(mine=true)` works.
   `set_my_channel` on an untracked channel fails.
6. `create_board` and `save_to_board` write rows the local web UI shows.
7. After calling every tool, `quota_usage` is unchanged and no request went
   to the YouTube Data API.
8. Every read tool raises the empty-database `ToolError` on a database with
   no tracked channels, except `status`.
9. All existing tests pass. New tests cover each tool.
10. `ytiq/README.md` and the root README describe the server, its tools,
    the local-only limit and the setup command.

## Test plan

- Fixture `mcp_db`: a temp-file database (monkeypatch `db.config.DB_PATH`,
  as the `client` fixture does), with `db.init`. A helper
  `seed(conn, channel_id, videos)` inserts channels and videos directly with
  set scores, so tests do not depend on scoring.
- Tools are tested through `mcp.Client(server)` in-process, plus one
  subprocess test that starts `ytiq mcp` over stdio and lists tools.
- `view_thumbnails` swaps `mcp_server.thumbnail_http` for an
  `httpx.MockTransport` that records hosts.
- **Pattern dataset.** Two tracked channels, all long-form, all 60 days old.
  Channel A: 10 videos. 4 wins, all with a digit in the title. Others: 2
  with a digit, 4 without. Channel B: 10 videos. 2 wins, both with a digit.
  Others: 2 with a digit, 6 without. No title has a year. Expected for
  `has_number`: with = 10 videos, 6 wins (0.6); without = 10 videos, 0 wins
  (0.0); `channels_agree` = higher 2, lower 0, of 2 (A has 6 and 4, B has 4
  and 6, so both pass the 3 and 3 rule); `insufficient` false. Population:
  20 videos, 6 wins, 14 others, 2 channels.
  `patterns.py` features get unit tests with literal titles, including
  "Top 10 tips" (number, starts with number), "Best laptops 2026" (year,
  not number), "GPT vs Claude" (no caps word) and "I tried THIS" (caps word,
  first person).

## Files

- New: `ytiq/queries.py`, `ytiq/patterns.py`, `ytiq/mcp_server.py`,
  `tests/test_mcp.py`, `tests/test_patterns.py`.
- Changed: `ytiq/app.py` (imports from `queries`), `ytiq/sync.py`
  (`baseline_median`), `ytiq/settings.py` (my channel helpers),
  `ytiq/__main__.py` (subcommand), `pyproject.toml` and `uv.lock` (`mcp`),
  `README.md`, `ytiq/README.md` (interface and invariants now point at
  `queries`).
