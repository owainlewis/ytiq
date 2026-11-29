# Pages

## Overview

This folder holds the route pages of the ytiq web app. Each file exports one
React page component. `channels.tsx` also exports `ChannelMenu`.
`web/src/App.tsx` imports them and maps each one to a URL path with
`createBrowserRouter`. `LoginPage` has no route: `RequireAuth` renders it in
place of any route while nobody is signed in.

Pages hold layout and local UI state only. They read and change server data
through the hooks in `web/src/lib/api.ts`. They build their screens from the
shared parts in `web/src/components/`.

## Interface

Exported symbols:

| Symbol | File | Route in `App.tsx` | Role |
| --- | --- | --- | --- |
| `FeedPage` | `feed.tsx` | `/` and `*` | Latest uploads from tracked channels, grouped by day. |
| `OutliersPage` | `outliers.tsx` | `/outliers` | Videos filtered and sorted by score, with a CSV export link. |
| `ChannelsPage` | `channels.tsx` | `/channels` | Table of tracked channels with an add form. |
| `ChannelMenu` | `channels.tsx` | none (shared component) | Row menu: refresh, open on YouTube, stop tracking. Props: `{ channel: Channel; onRemoved?: () => void }`. Also used by `channel.tsx`. |
| `ChannelPage` | `channel.tsx` | `/channels/:id` | One channel: stats card and its videos. |
| `BoardsPage` | `boards.tsx` | `/boards` | Grid of boards with a "New board" dialog. |
| `BoardPage` | `board.tsx` | `/boards/:id` | One board: saved videos, add by URL, edit, delete. |
| `SettingsPage` | `settings.tsx` | `/settings` | Sections YouTube (key field), Claude (`McpTokens`) and Transcripts (Supadata key field). |
| `SetupPage` | `setup.tsx` | `/setup` | First-run setup in two steps. |
| `LoginPage` | `login.tsx` | none (rendered by `RequireAuth`) | Email and password sign-in. Props: `{ hasUsers: boolean }`. When false, it tells you to run `ytiq user add`. |

All page components except `LoginPage` take no props.

File-local helpers (not exported): `AddByUrl` (`board.tsx`), `BoardCard`
(`boards.tsx`), `Metric` (`channel.tsx`), `groupByDay` and `PAGE` (`feed.tsx`),
`SORTS` and `PAGE` (`outliers.tsx`), `STEPS`, `ChannelsStep` and `Step`
(`setup.tsx`).

URL search params read through `useParam` (`web/src/components/filters.tsx`):

| Page | Param | Fallback |
| --- | --- | --- |
| `FeedPage` | `days` | `30` |
| `FeedPage` | `channel_id` | `all` |
| `FeedPage` | `shorts` | empty |
| `FeedPage` | `q` | empty |
| `OutliersPage` | `sort` | `score` |
| `OutliersPage` | `days` | `90` |
| `OutliersPage` | `min_score` | `2` |
| `OutliersPage` | `channel_id` | `all` |
| `OutliersPage` | `shorts` | empty |
| `OutliersPage` | `q` | empty |
| `ChannelPage` | `sort` | `newest` |
| `ChannelPage` | `shorts` | empty |

This folder has no subdirectories.

## Invariants

- `SetupPage` is the only page routed outside `Layout` in `App.tsx`. It is not
  wrapped by `RequireKey` and renders without the sidebar. It is wrapped by
  `RequireAuth`, like every route.
- `LoginPage` and `SetupPage` render inside `FullPage` and `FullPageCard`.
- `LoginPage` shows the `useLogin` error message under the form. A good
  sign-in sets `["me"]`, so `RequireAuth` renders the route.
- `FeedPage` always asks for `sort: "newest"` (`feed.tsx:useVideos` call).
- `FeedPage` and `OutliersPage` page by 60 (`PAGE`). "Load more" shows only when
  `videos.length >= limit`, and each click adds `PAGE` to `limit`.
- `ChannelPage` asks for a fixed `limit: 200` and has no "Load more".
- `OutliersPage` sends `min_score` as an empty string when the param is `any`
  (`outliers.tsx:query`).
- `OutliersPage` builds the CSV link from `query`, which leaves out `limit`. The
  on-screen list adds `limit`.
- `shorts` is passed to `useVideos` as a boolean: `shorts === "true"`.
- `BoardPage` and `ChannelPage` read the `:id` route param and default it to
  `""`. On a query error they render a "not found" state with a link back to
  the list page.
- `SetupPage` step order is fixed by `STEPS`: Connect YouTube, Add channels.
  Saving the YouTube key moves to step 1 (`KeyField` `onSaved`).
  "Open my feed" is disabled while `channels.length === 0`.
- `ChannelMenu` shows "Stop tracking" only when `channel.tracked` is true.
- `BoardCard` shows at most 4 cover images (`board.covers.slice(0, 4)`).
- `AddByUrl` does not submit when the trimmed URL is empty.
- The key field names are `youtube_api_key` (`settings.tsx`, `setup.tsx`) and
  `supadata_api_key` (`settings.tsx`).

## Side Effects

- Network reads through `web/src/lib/api.ts` hooks: `useChannels`, `useChannel`,
  `useVideos`, `useBoards`, `useBoard`, `useSettings`.
- Network writes through `web/src/lib/api.ts` mutation hooks:
  - `ChannelMenu`: `useRefreshChannel` (`POST /api/channels/{id}/refresh`) and
    `useUntrackChannel` (`DELETE /api/channels/{id}`).
  - `BoardPage`: `useDeleteBoard` (`DELETE /api/boards/{id}`).
  - `AddByUrl` in `board.tsx`: `useBoardItem` (`POST /api/boards/{boardId}/items`).
  - `LoginPage`: `useLogin` (`POST /api/auth/login`).
- Navigation with `useNavigate`:
  - `BoardPage` goes to `/boards` after a delete.
  - `BoardsPage` goes to `/boards/{id}` after a board is created.
  - `ChannelsPage` goes to `/channels/{id}` on a row click.
  - `ChannelPage` goes to `/channels` after the channel is untracked.
  - `SetupPage` (`ChannelsStep`) goes to `/` with `replace: true`.
- URL changes: `OutliersPage` and `ChannelPage` set the `sort` search param
  through `useParam`, which replaces the history entry.
- Toast: `AddByUrl` calls `toast.success("Saved")` from `sonner`.
- File download: `OutliersPage` renders a download link to
  `videosCsvUrl(query)`.
- External link: `ChannelMenu` opens
  `https://www.youtube.com/channel/{channel.id}` in a new tab.

## Verification

There is no test script. Run these from `web/`:

- Run: `pnpm build`
- Run: `pnpm lint`
