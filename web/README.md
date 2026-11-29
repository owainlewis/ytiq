# web

## Overview

The ytiq web UI: React, TypeScript, Vite, Tailwind and shadcn/ui. It is a
single-page app that talks to the FastAPI backend over `/api`. The build
output goes into `../ytiq/static`, which the backend serves.

## Interface

- `package.json` scripts:
  - `pnpm dev`: Vite dev server with hot reload.
  - `pnpm build`: `tsc -b && vite build`.
  - `pnpm lint`: `oxlint`.
  - `pnpm preview`: `vite preview`.
- `vite.config.ts`: default export from `defineConfig`. Plugins are `react()`
  and `tailwindcss()`.
- `index.html`: the page shell that loads the app.
- `components.json`: shadcn/ui settings.
- Subdirectories:
  - [src](./src/README.md): entry point, router, pages, components, API
    client.
  - `public/`: static files copied as they are (`favicon.svg`). No contract.

## Invariants

- [`vite.config.ts:build`] The build writes to `../ytiq/static` with
  `emptyOutDir: true`. Each build clears that folder first, so do not edit
  files in `ytiq/static` by hand.
- [`vite.config.ts:server`] In dev, requests to `/api` are proxied to
  `http://127.0.0.1:8000`. The backend must be running there.
- [`vite.config.ts:resolve`] The `@` alias points to `./src`.
  `tsconfig.app.json` has the matching `@/*` path.
- [`package.json:scripts`] `pnpm build` type-checks first. A type error stops
  the build.

## Side Effects

- `pnpm build` deletes and rewrites `../ytiq/static`.
- `pnpm dev` starts a local dev server and forwards `/api` calls to port 8000.

## Verification

- Run: `pnpm build` and `pnpm lint`. There is no test script.

## Template notes

The text below came with the Vite template.

This template provides a minimal setup to get React working in Vite with HMR and some Oxlint rules.

Currently, two official plugins are available:

- [@vitejs/plugin-react](https://github.com/vitejs/vite-plugin-react/blob/main/packages/plugin-react) uses [Oxc](https://oxc.rs)
- [@vitejs/plugin-react-swc](https://github.com/vitejs/vite-plugin-react/blob/main/packages/plugin-react-swc) uses [SWC](https://swc.rs/)

### React Compiler

The React Compiler is not enabled on this template because of its impact on dev & build performances. To add it, see [this documentation](https://react.dev/learn/react-compiler/installation).

### Expanding the Oxlint configuration

If you are developing a production application, we recommend enabling type-aware lint rules by installing `oxlint-tsgolint` and editing `.oxlintrc.json`:

```json
{
  "$schema": "./node_modules/oxlint/configuration_schema.json",
  "plugins": ["react", "typescript", "oxc"],
  "options": {
    "typeAware": true
  },
  "rules": {
    "react/rules-of-hooks": "error",
    "react/only-export-components": ["warn", { "allowConstantExport": true }]
  }
}
```

See the [Oxlint rules documentation](https://oxc.rs/docs/guide/usage/linter/rules) for the full list of rules and categories.
