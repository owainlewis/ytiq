set dotenv-load

default:
    @just --list

# Install backend and web dependencies
install:
    uv sync
    cd web && pnpm install

# Run API (:8000) and web UI (:5173) together with hot reload
dev:
    #!/usr/bin/env bash
    set -euo pipefail
    trap 'kill 0' EXIT
    uv run ytiq --reload &
    (cd web && pnpm dev) &
    wait

# Run the API only
server:
    uv run ytiq --reload

# Run the web UI only
web:
    cd web && pnpm dev

# Build the UI into ytiq/static and serve it from FastAPI on :8000
start: build
    uv run ytiq

# Build the UI into ytiq/static
build:
    cd web && pnpm build

# Run the same checks as pull request CI (install dependencies first).
check:
    bash tools/check.sh

# Run backend tests
test:
    uv run pytest

# Deploy to Cloud Run behind Google sign-in. Needs YTIQ_PROJECT and YTIQ_IAP_MEMBER (see deploy/README.md)
deploy:
    deploy/deploy.sh

# Save an API key to Secret Manager, e.g. `just secret youtube-api-key`. Run `just deploy` after.
secret name:
    #!/usr/bin/env bash
    set -euo pipefail
    project="${YTIQ_PROJECT:?set YTIQ_PROJECT first}"
    read -rsp "Paste the value for {{name}}: " value; echo
    printf %s "$value" | gcloud --project "$project" secrets versions add "{{name}}" --data-file=-
