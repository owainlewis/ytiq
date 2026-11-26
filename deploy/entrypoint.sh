#!/bin/sh
# Restore the database from the replica, then run ytiq under Litestream.
# Litestream passes SIGTERM to ytiq and does a last sync before it exits.
set -eu

: "${LITESTREAM_REPLICA_URL:?set LITESTREAM_REPLICA_URL, e.g. gcs://my-bucket/ytiq.db}"

mkdir -p "$(dirname "$YTIQ_DB_PATH")"
litestream restore -if-db-not-exists -if-replica-exists "$YTIQ_DB_PATH"

exec litestream replicate -exec "ytiq --host 0.0.0.0 --port ${PORT} --no-browser"
