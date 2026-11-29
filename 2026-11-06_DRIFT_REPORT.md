# Drift Report, 2026-11-06

Scope: the nine `README.md` contracts in this repo, each compared with the
source by a fresh reviewer.

How to read it:

- **Fixed** means the statement was wrong in text that `egm-bootstrap` wrote
  today. It has been corrected in the README already.
- **Open** means nothing was changed. It needs your call.
- Code was not changed anywhere. Items under "Possible code issues" came from
  reading the code, not from running it.

## Possible code issues

These surfaced while checking the docs. They are about the code, not the docs.

- Open. `list_videos` passes `min(limit, 200)` with no lower bound. A negative
  `limit` reaches SQLite as `LIMIT -1`, which returns every row
  (`ytiq/app.py:329`).
- Open. The first quota spend of a day is a plain insert and is not checked
  against `DAILY_QUOTA_LIMIT`. A 100 unit search passes even if the limit is
  set below 100 (`ytiq/youtube.py:98-106`).
- Open. A YouTube key can be saved unchecked when the local quota is used up:
  `check_youtube_key` treats `QuotaExceeded` as success, and `_spend` raises it
  before any network call (`ytiq/app.py:125-126`, `ytiq/youtube.py:105-111`).
- Open. `refresh_due` catches `YouTubeError` only. An `httpx.HTTPError` aborts
  the whole refresh run (`ytiq/sync.py:120-124`). The same error in
  `add_channel`, `refresh_channel` and `add_item` surfaces as a 500
  (`ytiq/app.py:96-102`).
- Open. A board note edit made less than 600 ms before the note unmounts is
  never sent, because the pending timer is cleared on unmount
  (`web/src/components/video-sheet.tsx:226-234`).
- Open. "Load more" on Feed and Outliers disappears once `limit` passes 200,
  because the server caps the page at 200 (`web/src/pages/feed.tsx:69`,
  `web/src/pages/outliers.tsx:119`, `ytiq/app.py:329`).
- Open. If `GET /api/status` fails, every route inside `Layout` stays blank.
  There is no error state (`web/src/App.tsx:26-27`).
- Open. `YouTube.__init__` makes a new `httpx.Client` on each request through
  `get_yt` and never closes it (`ytiq/youtube.py:84`, `ytiq/app.py:80`).
- Open. `multiplier` renders scores just under 10, such as 9.96, as `10.0×`
  (`web/src/lib/format.ts:37`).
- Open. `request` uses the JSON `detail` field as the error message without a
  string check. A non-string `detail` would read `[object Object]`
  (`web/src/lib/api.ts:111`).

## README.md

Hand-written sections (all open):

- "Code layout" says `ytiq/app.py` has a scheduler. There is none: one refresh
  thread at startup and one per manual refresh (`ytiq/app.py:30-63`). The
  Quota section already says there is no background timer.
- "Adding a channel by name, not URL or @handle, uses search and costs 100." A
  `youtube.com/c/<name>` URL also goes to search (`ytiq/youtube.py:42`). The
  full cost of a search add is 103 units.
- "Snapshots are taken on each refresh." A snapshot is skipped when the last
  one for that video is under 1 hour old (`ytiq/sync.py:193`).
- "Views/day needs at least two refreshes about a day apart." It uses the
  newest snapshot that is at least 20 hours old. With none, a video under 3
  days old gets its lifetime rate, so one refresh is enough for new videos
  (`ytiq/sync.py:201-215`).
- "Rising sorts by views/day relative to channel size." Channel size here is
  the channel's long-form median views, not subscribers, and it is used for
  Shorts too (`ytiq/app.py:279`, `ytiq/sync.py:231-232`).
- The score rule does not say a format needs at least 3 baseline videos, or
  the score is empty (`ytiq/sync.py:230`).
- "Channels refresh when the app starts and when you press refresh." Three
  more triggers exist: the per-channel refresh, adding a channel, and saving a
  video from an unknown channel to a board. The startup refresh also needs a
  YouTube key (`ytiq/app.py:62`, `ytiq/app.py:250-253`, `ytiq/sync.py:257-263`).
- Quota costs not listed: the key check on save costs 1 unit, and saving a
  video from an unknown channel costs about 4.
- "Code layout" leaves out `analysis.py`, `transcripts.py`, `db.py`,
  `config.py` and `__main__.py`.
- `YTIQ_AVATAR_DIR` and `YTIQ_ANALYSIS_MODEL` are not mentioned. Avatars follow
  the database folder only when `YTIQ_AVATAR_DIR` is unset
  (`ytiq/config.py:12-17`).
- The `justfile` and its recipes are not mentioned.
- The feature list leaves out CSV export and the Channels page.

Blueprint section (written today):

- Fixed. "The UI reaches the backend only through the `request` function."
  Avatar images and the CSV link load straight from a URL
  (`web/src/components/video-card.tsx:28`, `web/src/lib/api.ts:130`).
- Fixed. "All app state is in one SQLite file." Cached avatars are files in
  `config.AVATAR_DIR`.
- Fixed. The quota line overstated the limit check. See the first-spend item
  above.
- Open. Global Side Effects leaves out: the HEAD request to
  `youtube.com/shorts/<id>`, the CLI opening the browser, `.env` loaded at
  import, and the `youtube-nocookie.com` player iframe.
- Open. The key names are also hard-coded in `SettingsIn` (`ytiq/app.py:107`),
  `KeyName` (`web/src/lib/api.ts:86`) and `web/src/pages/setup.tsx`.

## ytiq/README.md

All names, signatures, routes, status codes, tables, indexes, env vars and
defaults match the code.

- Fixed. "`put_settings` checks every changed key." Only the YouTube and
  Claude keys have a check (`ytiq/app.py:155`, `ytiq/app.py:168`).
- Fixed. "`list_videos` caps `limit` at 200." There is no lower bound.
- Fixed. The quota spend was described as always checked. The first spend of a
  day is not.
- Fixed. `channels` was listed as written by `sync` only. `untrack_channel`
  also writes it (`ytiq/app.py:260`).
- Fixed. The error mapping was stated for all of `app.py`. It applies to three
  routes.
- Open. "Empty string clears a key." The row is stored as `""` and
  `settings.get` then falls back to the env var, so a key that is also in the
  environment stays set (`ytiq/settings.py:20-30`).
- Open. Timestamps: `channels.added_at` and `boards.created_at` use the SQLite
  default `datetime('now')`, not the `sync.TS` format (`ytiq/db.py:19`,
  `ytiq/db.py:56`).
- Open. The score is also `NULL` when the median is 0 (`ytiq/sync.py:234`).
- Open. "Writes avatar JPEGs." Any `image/*` type is saved as `<id>.jpg` and
  served as `image/jpeg` (`ytiq/sync.py:142`, `ytiq/app.py:241`).
- Open. `QuotaExceeded` is also raised on an API 403 with "quota" in the
  message (`ytiq/youtube.py:118-119`).
- Open, not documented:
  - `youtube.API` constant.
  - Saving a YouTube key makes a real `channels` call and spends 1 unit.
  - Key check status codes: 400 or 502.
  - `save_video` on a new channel runs a full `refresh_channel`.
  - `add_channel` accepts a video reference and tracks that video's channel.
  - `list_videos` and `export_videos` leave out Shorts unless `shorts=true`.
    Defaults `limit=60`, `offset=0`, `sort="newest"`.
  - Route details: 404 cases on `update_board`, `add_item`, `analyze_video`;
    `status` returns `last_refreshed`; `channel_avatar` sets
    `Cache-Control: public, max-age=3600`.
  - `stored_analysis` adds `has_transcript`, `model`, `created_at`.
  - `db.connect` skips folder creation for `:memory:`.
  - `is_short` sends a `Cookie: SOCS=CAI` header and falls back to
    `duration <= 60`.
  - `Transcripts` and `Analyzer` make their own HTTP client when none is
    passed. `Analyzer.analyze` builds the Anthropic client on first use.
  - `main()` runs uvicorn with `log_level="warning"`.

## web/README.md

- Open. `.oxlintrc.json` is not listed. `pnpm lint` runs with it.
- Open. `tsconfig.json` is not listed. `tsc -b` uses it as the project root.
- Open. No dev port is given. The root README says `:5173`, which is the Vite
  default.

## web/src/README.md

- Open. `useStatus` polls every 30 seconds, and every 2 seconds during a
  refresh. This overrides the query defaults for that query
  (`web/src/lib/api.ts:134-139`).
- Open. "Imports use the `@/` alias." `main.tsx` uses relative imports.

## web/src/components/README.md

Both export tables, endpoint paths and timing values match the code.

- Fixed. "`App.tsx` provides all three" providers. `SidebarProvider` and
  `VideoSheet` are mounted only inside `Layout`, so `/setup` has neither.
- Open. `ScoreBadge`, `VideoCard` and `AppSidebar` render `Tooltip`, so they
  need a `TooltipProvider`. This is not listed as a requirement.
- Open, not documented:
  - `AppSidebar` mounts `NewBoardDialog`, so it also sends `POST /api/boards`
    and navigates to `/boards/:id`. Its refresh button is disabled while
    running or with no key.
  - Toasts: `AddChannelForm` shows a success toast. Every mutation hook except
    `useSaveSettings` shows an error toast.
  - `KeyField` shows a save error inline, trims the value and skips blank
    submits.
  - `OptionFilter` default `className = "w-36"`.
  - `ChannelFilter` loads avatar images.
  - `VideoSheet` embeds `SaveMenu` and `ChannelAvatar`, so it also reads
    `GET /api/boards` and can create boards. It links to `/channels/:id` and
    `/boards/:id`.
  - `NewBoardDialog` sends `name` and `description` untrimmed. `SaveMenu`
    trims the name.
- Open. "`page.tsx` has no side effects of its own." `PageHeader` renders
  `SidebarTrigger`, which writes the sidebar cookie when clicked.

## web/src/components/ui/README.md

- Fixed. "`Sidebar` renders as a `Sheet` when `useIsMobile()` is true." Not
  when `collapsible` is `"none"`, and the hook is called by `SidebarProvider`.
- Fixed. "Files here import `cn`." `sonner.tsx` does not.
- Open, not documented:
  - `InputGroupAddon` focuses the sibling input on click.
  - `SidebarProvider` adds a `matchMedia` listener through `useIsMobile`.
  - `SidebarTrigger`, `SidebarRail` and `SidebarMenuButton` also call
    `useSidebar` and throw without the provider.
  - The `sidebar_state` cookie is written on desktop only.
  - `InputGroupButton` defaults `type` to `"button"` and accepts four sizes.
  - `DialogFooter` and `CommandDialog` take `showCloseButton`, default `false`.
  - `Sidebar` defaults: `side = "left"`, `variant = "sidebar"`,
    `collapsible = "offcanvas"`.
  - `command.tsx` wraps `cmdk` and `sonner.tsx` wraps `sonner`, not Radix.
- Open. `data-slot` is set per file, not per component. `InputGroupText` sets
  none.

## web/src/pages/README.md

- Fixed. Four write endpoints were written without the `/api` prefix.
- Fixed. "Each file exports one page component." `channels.tsx` also exports
  `ChannelMenu`.
- Open, not documented:
  - `limit` is local state and is not reset when filters change.
  - Writes made through shared components: `AddChannelForm`, `KeyField`,
    `NewBoardDialog`.
  - `FeedPage` shows a different screen with zero channels.
  - `<Link>` navigation: Outliers to `/channels`, `BoardCard` to
    `/boards/{id}`, `ChannelPage` back arrow.
  - `SetupPage` Back, Continue and Skip buttons.
  - `AddByUrl` clears the input after a save.
  - `ChannelsPage` stops click propagation on the menu cell.
- Open. `channel.tracked` is a number, tested for truthiness.

## web/src/lib/README.md

All exported symbols, query keys, methods, paths, on-success behavior and poll
timings match the code and the backend routes.

- Open. `useAnalyze` only updates a `["video", videoId]` entry that is already
  cached.
- Open. `useVideo` is also disabled for an empty string id, not only `null`.
- Open. An invalid stored theme string is returned unchecked
  (`web/src/lib/theme.ts:11`).
- Open. `dayBucket` uses elapsed 24-hour periods, not calendar days. "Today"
  means the last 24 hours.
- Open. `ago` returns "just now" for a future or invalid date, and can read
  "yesterday" or "last week".
- Open. The server caps `limit` at 200 and defaults it to 60. The README lists
  `limit` with no bound.

## web/src/hooks/README.md

No drift detected.
