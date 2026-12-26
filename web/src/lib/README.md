# lib

## Overview

Shared code for the web app that is not a React component. It holds the API
client and its data types, display formatters, the theme store, and the class
name helper. Pages and components import from here with the `@/lib/...` alias.

## Interface

### `api.ts`

Data types returned by the server:

- `Video`, `VideoDetail`, `Analysis`
- `Channel`
- `Board`, `BoardDetail`
- `Status`
- `KeyName`, `KeyState`, `Settings`
- `VideoQuery` (filters for the video list: `sort`, `days`, `channel_id`,
  `shorts`, `min_score`, `q`, `limit`)

`MAX_VIDEO_LIMIT` is 200, matching the `/api/videos` bound.

URL helper:

- `videosCsvUrl(query)`: returns the `/api/videos.csv` URL for the same filters
  as `useVideos`. It drops `limit`.

Query hooks (TanStack Query):

| Hook | Request | Query key |
| --- | --- | --- |
| `useStatus()` | `GET /api/status` | `["status"]` |
| `useChannels()` | `GET /api/channels` | `["channels"]` |
| `useChannel(id)` | `GET /api/channels/{id}` | `["channels", id]` |
| `useVideos(q)` | `GET /api/videos?{filters}` | `["videos", q]` |
| `useVideo(id)` | `GET /api/videos/{id}` | `["video", id]` |
| `useBoards()` | `GET /api/boards` | `["boards"]` |
| `useBoard(id)` | `GET /api/boards/{id}` | `["boards", id]` |
| `useSettings()` | `GET /api/settings` | `["settings"]` |

Mutation hooks (TanStack Query):

| Hook | Request | On success |
| --- | --- | --- |
| `useSaveSettings()` | `PUT /api/settings` | Sets `["settings"]`, invalidates `["status"]` |
| `useAddChannel()` | `POST /api/channels` | Success toast, invalidates all queries |
| `useRefreshChannel()` | `POST /api/channels/{id}/refresh` | Success toast, invalidates all queries |
| `useUntrackChannel()` | `DELETE /api/channels/{id}` | Invalidates all queries |
| `useRefreshAll()` | `POST /api/refresh` | Invalidates `["status"]` |
| `useCreateBoard()` | `POST /api/boards` | Invalidates `["boards"]` |
| `useUpdateBoard(id)` | `PATCH /api/boards/{id}` | Invalidates `["boards"]` |
| `useDeleteBoard()` | `DELETE /api/boards/{id}` | Invalidates all queries |
| `useBoardItem()` | `POST /api/boards/{boardId}/items`, or `DELETE /api/boards/{boardId}/items/{video}` when `remove` is set | Invalidates all queries |
| `useAnalyze()` | `POST /api/videos/{videoId}/analysis`, with `?redo=true` when `redo` is set | Writes the analysis into `["video", videoId]` |
| `useUpdateNote()` | `PATCH /api/boards/{boardId}/items/{videoId}` | Invalidates `["boards", String(boardId)]` and `["video", videoId]` |

### `format.ts`

- `compact(n)`: short number text, such as `1.2K`. Returns an en dash for
  `null` or `undefined`.
- `ago(iso)`: relative time text. Returns `"never"` for an empty value and
  `"just now"` for under a minute.
- `ageDays(iso)`: age of a date in days, as a fraction.
- `duration(sec)`: `m:ss` or `h:mm:ss`. Returns `""` for `0`, `null`, or
  `undefined`.
- `multiplier(score)`: score with a `×` sign. One decimal place below 10, a
  whole number from 10 up.
- `dayBucket(iso)`: `"Today"`, `"Yesterday"`, `"This week"`, `"This month"`, or
  `"Earlier"`.

### `theme.ts`

- `Theme`: `"light" | "dark" | "system"`.
- `setTheme(t)`: saves the choice and applies it.
- `useTheme()`: React hook that returns the stored choice and updates when it
  changes.
- `isDark()`: true when the `dark` class is on the root element.

### `utils.ts`

- `cn`: re-export of `cn` from the `cn` package.

## Invariants

- Every request goes through the private `request` function in `api.ts`, which
  adds the `/api` prefix to the path.
- A response that is not OK throws an `Error`. The message is the `detail`
  field of the JSON body, or the status text if there is none.
- A `204` response resolves to `null`.
- A request sets a body and the `Content-Type: application/json` header only
  when `json` is passed. Other `headers` or `body` values passed in `init` are
  replaced.
- The private `qs` function leaves out filters that are `undefined`, `""`,
  `"all"`, or `false`.
- `useBoard` takes a string id. `useUpdateNote` relies on this: it invalidates
  `["boards", String(boardId)]`.
- `useVideo` does not fetch while `id` is `null`.
- `useVideos` keeps showing the previous data while new filters load
  (`keepPreviousData`).
- `useStatus` polls every 2 seconds while `running` is true, and every 30
  seconds otherwise.
- Every mutation hook shows an error toast on failure, except
  `useSaveSettings`. Its caller must handle the error.
- The theme is stored in `localStorage` under the key `ytiq-theme`. A missing
  value, or blocked storage, means `"system"`.
- Dark mode is on when the theme is `"dark"`, or when it is `"system"` and the
  OS prefers dark.
- `theme.ts` reads `window` and `document` when it is imported, so it only
  works in a browser.
- `format.ts` formats numbers and relative times with the `"en"` locale.

## Side Effects

- Network: `fetch` calls to the `/api/...` routes listed above.
- UI: `sonner` toasts on mutation errors, and on success for `useAddChannel`
  and `useRefreshChannel`.
- Cache: mutation hooks write to or invalidate the TanStack Query cache.
- Storage: `setTheme` writes `ytiq-theme` to `localStorage`.
- DOM: `theme.ts` toggles the `dark` class on `document.documentElement`.
- Import time: `theme.ts` applies the stored theme once and adds a `change`
  listener to the `(prefers-color-scheme: dark)` media query. The listener is
  never removed.
- Clock: `ago`, `ageDays`, and `dayBucket` read `Date.now()`.

## Verification

There is no test script. Run these from `web/`:

- Run: `pnpm build`
- Run: `pnpm lint`
