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

# Run backend tests
test:
    uv run pytest

# Create a sign-in account, or set its password
user email:
    uv run ytiq user add {{email}}

# Deploy to Cloud Run. Needs YTIQ_PROJECT, YTIQ_ADMIN_EMAIL and the admin-password secret (see deploy/README.md)
deploy:
    deploy/deploy.sh

# Save a secret to Secret Manager, e.g. `just secret admin-password`. Run `just deploy` after.
secret name:
    #!/usr/bin/env bash
    set -euo pipefail
    project="${YTIQ_PROJECT:?set YTIQ_PROJECT first}"
    gcloud --project "$project" secrets describe "{{name}}" >/dev/null 2>&1 \
      || gcloud --project "$project" --quiet secrets create "{{name}}" --replication-policy automatic
    read -rsp "Paste the value for {{name}}: " value; echo
    printf %s "$value" | gcloud --project "$project" secrets versions add "{{name}}" --data-file=-
