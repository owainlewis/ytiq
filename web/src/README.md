# web/src

## Overview

Source of the ytiq web UI. This folder holds the entry point, the router and
app shell, and the global stylesheet. Screens, shared components, hooks and the
API client live in the subdirectories.

## Interface

- `main.tsx`: entry point. Renders `<App />` inside `StrictMode` into the
  element with id `root`, and imports `index.css`.
- `App.tsx`: default export `App`. It mounts `QueryClientProvider`,
  `TooltipProvider` (`delayDuration={300}`), `RouterProvider` and `Toaster`
  (`position="bottom-right"`).
- Routes in `App.tsx` (`router`). Every route is wrapped in `RequireAuth`:
  - `/setup`: `SetupPage`, outside `Layout`
  - `/` and `*`: `FeedPage`
  - `/outliers`: `OutliersPage`
  - `/channels`: `ChannelsPage`
  - `/channels/:id`: `ChannelPage`
  - `/boards`: `BoardsPage`
  - `/boards/:id`: `BoardPage`
  - `/settings`: `SettingsPage`
- `index.css`: Tailwind entry. Imports `tailwindcss`, `tw-animate-css`,
  `shadcn/tailwind.css` and the Geist font, and defines the theme color
  variables and the `dark` variant.
- Subdirectories:
  - [pages](./pages/README.md): one page component per route.
  - [components](./components/README.md): app components and the shadcn/ui
    primitives in [components/ui](./components/ui/README.md).
  - [lib](./lib/README.md): API client and query hooks, formatters, theme
    store, `cn`.
  - [hooks](./hooks/README.md): `useIsMobile`.

## Invariants

- [`App.tsx:RequireAuth`] Every route waits for `useMe()`. It renders nothing
  until it loads, and renders `LoginPage` (with `hasUsers`) in place of the
  route while nobody is signed in. It registers `setOnSignedOut`, so any later
  401 from the API sets `["me"]` to signed out and shows the login page.
- [`App.tsx:RequireKey`] Every route inside `Layout` waits for `useStatus()`.
  It renders nothing until the status loads, and redirects to `/setup` when
  `api_key_configured` is false.
- [`App.tsx:router`] `/setup` is the only route outside `Layout`, so it has no
  sidebar and no key check. It still needs a signed-in user.
- [`App.tsx:Layout`] `Layout` mounts `SidebarProvider`, `AppSidebar` and one
  `VideoSheet`. Components that call `useSidebar` or open a video depend on
  this.
- [`App.tsx:queryClient`] Query defaults are `staleTime: 30_000`,
  `refetchOnWindowFocus: false` and `retry: 1`.
- [`App.tsx:router`] An unknown path renders `FeedPage`.
- Imports use the `@/` alias, which maps to this folder
  (`../vite.config.ts`, `../tsconfig.app.json`).

## Side Effects

- [`main.tsx`] Mounts the React tree into the DOM node `root`. It throws at
  startup if that node is missing.
- [`App.tsx:RequireAuth`] Calls `GET /api/auth/me` through `useMe`.
- [`App.tsx:RequireKey`] Calls `GET /api/status` through `useStatus` and can
  redirect the browser to `/setup`.
- [`App.tsx:router`] `createBrowserRouter` reads and writes browser history.

## Verification

- Run from `web/`: `pnpm build` (runs `tsc -b && vite build`) and `pnpm lint`.
  There is no test script.
