# hooks

## Overview

Shared React hooks for the web app that are not tied to the API. It holds one
hook, which reports whether the window is at mobile width.

## Interface

### `use-mobile.ts`

- `useIsMobile()`: returns `true` when the window is narrower than 768 pixels,
  and `false` otherwise.

## Invariants

- The breakpoint is the private constant `MOBILE_BREAKPOINT`, set to `768`.
  Mobile means `window.innerWidth < 768`.
- The hook always returns a boolean. It returns `false` on the first render,
  before its effect has measured the window.
- The value updates when the `(max-width: 767px)` media query changes.

## Side Effects

- Adds a `change` listener to a `window.matchMedia` query when the component
  mounts, and removes it when the component unmounts.
- Reads `window.innerWidth`.

## Verification

There is no test script. Run these from `web/`:

- Run: `pnpm build`
- Run: `pnpm lint`
