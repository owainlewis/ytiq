#!/usr/bin/env bash
# Offline tests against disposable data, with no configured API keys.
set -euo pipefail
cd "$(dirname "$0")/.."
scratch="$(mktemp -d)"
trap 'rm -rf "$scratch"' EXIT
PYTHON_DOTENV_DISABLED=1 \
  YTIQ_DB_PATH="$scratch/ytiq.db" YTIQ_HOSTED_DB_PATH="$scratch/hosted.db" \
  YTIQ_AVATAR_DIR="$scratch/avatars" YTIQ_PROJECT="" YTIQ_REPLICA_URL="" \
  YOUTUBE_API_KEY="" SUPADATA_API_KEY="" ANTHROPIC_API_KEY="" \
  uv run --frozen --offline pytest
(cd web && pnpm lint && pnpm build)
