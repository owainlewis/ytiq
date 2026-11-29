# Spec: pull hosted data into the MCP server

Status: draft, 2026-11-28

## Context

The MCP server (`docs/specs/2026-11-28-mcp-server.md`) reads the local SQLite
file at `config.DB_PATH`. The creator's real niche data lives in the Cloud Run
deploy, behind IAP. Litestream streams that database to
`gcs://<project>-ytiq-db/ytiq.db` about once a second (`deploy/README.md`).
The local file has one tracked channel, so the MCP server answers from almost
nothing.

## Goal

One command gets the hosted data into the MCP server, without touching the
local database and without new auth on the hosted app.

## Options

1. **`ytiq pull`: restore the Litestream replica into a local read copy.**
   Uses the creator's own Google login (`gcloud auth application-default
   login`), which already has access to the bucket. No change to the hosted
   app or IAP. The existing stdio server works as is. Data is as fresh as the
   last pull, and writes made through MCP stay in the copy.
2. **MCP over HTTP from the hosted FastAPI app.** Always fresh, and board
   writes reach the hosted UI. But IAP only lets in browser sessions or
   Google-signed ID tokens. MCP clients would need a token for the IAP OAuth
   client, refreshed every hour, sent as a header. Claude Code and Claude
   Desktop have no built-in way to do that, so it needs a local proxy anyway.
   It also adds an HTTP MCP transport, auth checks and a deploy.

**Choice: option 1.** It is much smaller and has no new attack surface on the
hosted app. Stale data is visible (`status` shows when the copy was pulled)
and fixed by running `ytiq pull` again. Confidence: high for one creator. If
board writes from Claude become the main use, option 2 is worth revisiting.

## Design

### `ytiq pull`

```
ytiq pull [--replica URL]
```

- **Replica URL.** `--replica`, else `YTIQ_REPLICA_URL`, else
  `gcs://${YTIQ_PROJECT}-ytiq-db/ytiq.db` (the bucket `deploy.sh` creates).
  Neither set: exit 1 with a message saying which to set.
- **Output.** `config.HOSTED_DB_PATH`: `YTIQ_HOSTED_DB_PATH`, default
  `hosted.db` next to `config.DB_PATH` (`~/.ytiq/hosted.db`). It MUST NOT be
  the same file as `config.DB_PATH`. If it is, exit 1 before restoring.
  `ytiq pull` never writes `config.DB_PATH`.
- **Litestream.** Shells out to `litestream restore -o <tmp> <url>`. The
  binary is `YTIQ_LITESTREAM`, default `litestream` on `PATH`. The server
  writes v0.3 replicas (Dockerfile pins 0.3.13). Litestream v0.5.0 to v0.5.6
  cannot read them, v0.5.7 and later can. So `pull` runs `litestream version`
  first and accepts `v0.3.x` or `v0.5.7+`, else exits 1 saying what to
  install. Missing binary: exit 1 with install help.
- **Steps.**
  1. Restore into `hosted.db.partial` (deleted first if left over).
  2. Check the restored file: `PRAGMA quick_check` is `ok`, and `db.init`
     runs on it so the schema matches this version of ytiq.
  3. Delete API keys from its `settings` table (`settings.KEYS`). The copy is
     for reading, and should not hold secrets.
  4. Carry over `my_channel_id` from the previous copy, if the hosted
     database has none. The hosted UI cannot set it, so it is set through MCP
     on the copy and must survive the next pull.
  5. Record `hosted_pulled_at` (UTC) in the copy's `settings`.
  6. Remove the old copy's `-wal` and `-shm` files, then atomically replace
     the old copy with the new one.
  Any failure leaves the previous copy as it was and removes the partial
  file.
- **Locks.** Only one pull runs at a time: a second one exits 1 at once
  (non-blocking lock on `hosted.db.partial.lock`). Steps 2 to 6 hold an
  exclusive lock on `hosted.db.lock`, and each hosted MCP tool call holds a
  shared lock on it, so a `set_my_channel` write can't land on the old copy
  after step 4 read it, and no tool call has the file open during the swap.
- **Output.** One line to stdout: path, tracked channels, videos, newest
  refresh. Litestream's stderr passes through on failure.

### `ytiq mcp --hosted`

- Points the server at `config.HOSTED_DB_PATH` instead of `config.DB_PATH`.
- No copy yet: every tool raises `ToolError` "No hosted copy at <path>. Run
  `ytiq pull` first." The server never creates an empty copy.
- **Board writes are refused.** `create_board` and `save_to_board` raise
  `ToolError`: the copy is replaced on the next pull, and the hosted UI would
  never see the change. The message says to save it in the hosted app and
  includes nothing else to act on.
- `set_my_channel` still works. It is a setting of the reader, not data the
  UI shows, and pull keeps it (step 4).
- `status` gains `source`: `{"kind": "local"}` or
  `{"kind": "hosted", "pulled_at": ...}`.

Client setup:

```bash
claude mcp add ytiq -- uvx --from git+https://github.com/owainlewis/ytiq ytiq mcp --hosted
```

## Out of scope

- Pulling on a timer, or from inside the MCP server.
- Pushing local changes back to the hosted copy.
- MCP over HTTP (option 2).

## Acceptance criteria

1. `ytiq pull` produces a copy the MCP server reads with `--hosted`. (Tests
   use a fake `litestream`. A real restore from GCS is checked by hand.)
2. `ytiq pull` never writes `config.DB_PATH`, refuses when the output path is
   the local database, and leaves the previous copy in place when restore or
   the check fails.
3. The copy has no API keys, keeps `my_channel_id` across pulls, and records
   `hosted_pulled_at`.
4. With `--hosted`, `create_board` and `save_to_board` fail with a clear
   message and write nothing. `status` shows the source.
5. Unsupported Litestream versions and a missing binary fail with install
   help.
6. Tests cover the above with a fake `litestream` script. READMEs document
   the command. `uv run python -m pytest` passes.
