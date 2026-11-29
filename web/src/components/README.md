# App Components

## Overview

Shared React components for the ytiq web app. They sit between the pages in
`web/src/pages` and the UI primitives in `./ui`. They render videos, boards,
filters, API key fields, MCP tokens, full-page cards and the app shell. Server data comes from the
TanStack Query hooks in `web/src/lib/api.ts`. View state that should survive a
reload lives in URL search params.

## Interface

All exports are named. Import with the `@/components/<file>` alias.

| File | Exports |
| --- | --- |
| `add-channel-form.tsx` | `AddChannelForm` |
| `app-sidebar.tsx` | `AppSidebar` |
| `filters.tsx` | `useParam`, `SearchFilter`, `ChannelFilter`, `OptionFilter`, `ShortsFilter`, `RANGES` |
| `full-page.tsx` | `FullPage`, `FullPageCard` |
| `key-field.tsx` | `KeyField` |
| `key-guides.tsx` | `YouTubeKeyGuide`, `SupadataKeyGuide` |
| `mcp-tokens.tsx` | `McpTokens` |
| `new-board-dialog.tsx` | `NewBoardDialog` |
| `page.tsx` | `PageHeader`, `PageBody`, `EmptyState`, `SectionLabel` |
| `save-menu.tsx` | `SaveMenu` |
| `score-badge.tsx` | `scoreTone`, `ScoreBadge` |
| `sparkline.tsx` | `Sparkline` |
| `video-card.tsx` | `useOpenVideo`, `ChannelAvatar`, `VideoCard`, `VideoCardSkeleton` |
| `video-grid.tsx` | `gridClass`, `VideoGrid` |
| `video-sheet.tsx` | `VideoSheet` |

What each export does:

- `AddChannelForm({ className?, autoFocus? })`: one text field that takes a
  handle, channel URL or video URL and starts tracking that channel.
- `AppSidebar()`: the app navigation. Links to `/`, `/outliers`, `/channels`,
  `/boards`, `/boards/:id` and `/settings`. Also shows refresh status, API
  quota use, the light, dark, system theme switch, and `Account`: the
  signed-in email with a sign out button.
- `useParam(key, fallback = "")`: returns `[value, set]` for one URL search
  param.
- `SearchFilter()`: title search bound to the `q` param.
- `ChannelFilter()`: channel select bound to the `channel_id` param, with
  fallback `"all"`.
- `OptionFilter({ param, fallback, options, className? })`: generic select
  bound to any param. `options` is a list of `[value, label]` pairs.
- `ShortsFilter()`: switch bound to the `shorts` param. On is `"true"`.
- `RANGES`: `[value, label]` pairs for date ranges: `7`, `30`, `90`, `365`,
  `all`.
- `FullPage({ children })`: the ytiq mark and name above centered content.
  Used by the login and setup pages, which sit outside the app shell.
- `FullPageCard({ children })`: the centered card inside `FullPage`.
- `KeyField({ name, state?, placeholder, onSaved? })`: paste, check and save
  one API key. `name` is a `KeyName` and `state` is a `KeyState` from
  `@/lib/api`.
- `YouTubeKeyGuide()`, `SupadataKeyGuide()`: static help text with links for
  getting each key.
- `McpTokens()`: lists MCP tokens, makes new ones and deletes them. A new
  token is shown once, inside a `claude mcp add` command to copy.
- `NewBoardDialog({ open, onOpenChange, onCreated?, board? })`: creates a
  board, or edits one when `board` is given.
- `PageHeader({ title, description?, actions?, children? })`: sticky page
  header. `children` render in a second row, used for filters.
- `PageBody({ children, className? })`: padded page content wrapper.
- `EmptyState({ icon, title, description?, children?, className? })`: dashed
  empty placeholder.
- `SectionLabel({ children })`: small uppercase section heading.
- `SaveMenu({ videoId, boardIds, children, align = "end" })`: popover to add
  or remove a video from boards, or create a board by name. `children` is the
  trigger element.
- `scoreTone(score)`: returns Tailwind classes for an outlier score.
- `ScoreBadge({ score, median?, className? })`: outlier score pill with a
  tooltip.
- `Sparkline({ points })`: SVG area chart of view snapshots. Each point is
  `{ taken_at, view_count }`.
- `useOpenVideo()`: returns `(id: string | null) => void`. It sets or clears
  the `v` search param.
- `ChannelAvatar({ channelId, name, className? })`: channel avatar image with
  a first-letter fallback.
- `VideoCard({ video, showNote? })`: one video tile. A click opens the video
  sheet.
- `VideoCardSkeleton()`: loading placeholder for a tile.
- `gridClass`: the shared responsive grid class string.
- `VideoGrid({ videos, loading?, empty?, showNotes?, className? })`: grid of
  `VideoCard`.
- `VideoSheet()`: video detail side sheet with the player, stats, growth chart
  and board notes.

Subdirectories:

- UI primitives: [./ui/README.md](./ui/README.md). shadcn/ui building blocks
  that these components compose.

## Invariants

- Filter state lives in the URL. `useParam` deletes the param when the value
  equals the fallback or is empty, and it always navigates with
  `replace: true` (`filters.tsx:useParam`).
- `SearchFilter` waits 300 ms after the last keystroke before it writes `q`.
- The open video is the `v` search param. `VideoSheet` is open when `v` is
  set. Opening pushes a history entry and closing replaces it
  (`video-card.tsx:useOpenVideo`).
- `VideoSheet` must be mounted once in the app shell for `VideoCard` clicks to
  show anything. `web/src/App.tsx` mounts it.
- Components that call `useParam`, `useOpenVideo`, `NavLink` or `Link` need a
  React Router context. Components that call hooks from `@/lib/api` need a
  `QueryClientProvider`. `AppSidebar` and `PageHeader` need a
  `SidebarProvider`. `web/src/App.tsx` provides the router,
  `QueryClientProvider`, `TooltipProvider` and `Toaster` for every route. It
  mounts `SidebarProvider` and `VideoSheet` only inside `Layout`, so the
  `/setup` route and the login page have neither.
- `scoreTone` has four bands: score 5 or more, 2 or more, 1 or more, and below
  1. `ScoreBadge` renders nothing when `score` is `null`.
- `VideoCard` treats a video under 7 days old as early. It hides the score
  badge when the video is early and its score is below 1.
- `VideoGrid` shows 10 skeletons only when `loading` is true and `videos` is
  undefined. With no videos it renders `empty`.
- `Sparkline` shows a placeholder when it has fewer than 2 points.
- `KeyField` never shows a saved key. It shows `state.preview` only, and adds
  "from .env" when `state.source` is `"env"`. The input is a password field
  until the user toggles it.
- `NewBoardDialog` and `SaveMenu` do not submit a blank name. `SaveMenu`
  offers "Create" only when no board has the same name, ignoring case.
- `SaveMenu` stops click propagation on its trigger and content, so it can sit
  inside a clickable `VideoCard`.
- Board note edits in `VideoSheet` save 600 ms after the last change.
- `McpTokens` keeps the new token only in component state. It is gone after a
  reload, and is cleared when that token is deleted. A blank name is sent as
  `Claude`.
- `Account` in `AppSidebar` renders nothing while nobody is signed in.

## Side Effects

Network calls go through hooks in `web/src/lib/api.ts`. Paths below are
relative to `/api`.

- `AddChannelForm`: `POST /channels` (`useAddChannel`).
- `AppSidebar`: reads `GET /boards`, `GET /channels` and `GET /status`. The
  refresh button sends `POST /refresh` (`useRefreshAll`). When `status.running`
  goes from true to false it shows a toast and invalidates every query.
  `Account` reads `GET /auth/me` and its button sends `POST /auth/logout`
  (`useLogout`).
- `AppSidebar` theme switch calls `setTheme` from `web/src/lib/theme.ts`,
  which writes `localStorage` and toggles the `dark` class on `<html>`.
- `ChannelFilter`: reads `GET /channels`.
- `KeyField`: `PUT /settings` (`useSaveSettings`).
- `McpTokens`: reads `GET /tokens`. Sends `POST /tokens` and
  `DELETE /tokens/:id`. The copy button writes to the clipboard.
- `NewBoardDialog`: `POST /boards` or `PATCH /boards/:id`.
- `SaveMenu`: reads `GET /boards`. Sends `POST /boards/:id/items`,
  `DELETE /boards/:id/items/:video` and `POST /boards`. Shows a toast on
  success.
- `ChannelAvatar`: loads the image from `/api/channels/:id/avatar`.
- `VideoCard`: loads `video.thumbnail_url` as an image.
- `VideoSheet`: reads `GET /videos/:id`. Sends
  `PATCH /boards/:id/items/:video` for notes and
  `DELETE /boards/:id/items/:video`. It embeds a
  `https://www.youtube-nocookie.com/embed/:id` iframe.
- `filters.tsx`, `useOpenVideo` and `VideoSheet` change URL search params,
  which changes browser history.
- `key-guides.tsx` and `VideoSheet` open external links in a new tab.
- `full-page.tsx`, `page.tsx`, `score-badge.tsx`, `sparkline.tsx` and `video-grid.tsx` have no
  side effects of their own.

## Verification

There is no test script. Run these from `web/`:

- Run: `pnpm build` (runs `tsc -b && vite build`)
- Run: `pnpm lint` (runs `oxlint`)
