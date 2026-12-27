# deploy

Runs ytiq on Google Cloud Run for one person, as a public service with ytiq's own sign-in.

## How it works

- **One container** (`Dockerfile` at the repo root): the UI is built with pnpm and served by FastAPI, the same as running ytiq locally.
- **Database**: SQLite lives on the container's disk, which is wiped when the instance stops. [Litestream](https://litestream.io) copies every write to a Cloud Storage bucket about once a second, and `entrypoint.sh` restores the file from the bucket when an instance starts.
- **Sign-in**: the service is public (`--no-invoker-iam-check`, which works even where the org blocks `allUsers`). The web app needs an email and password (a session cookie), and `/mcp` needs a bearer token made in Settings. The default account is `YTIQ_ADMIN_EMAIL`, with its password from the `admin-password` secret. Changing the secret and deploying again changes the password.
- **Keys**: Secret Manager secrets `youtube-api-key` and `supadata-api-key`, passed in as environment variables. A key saved in the app's Settings still wins.
- **Cost**: min 0 instances, so the service scales to zero when idle. CPU stays on while an instance is up. Standard-mode retention also needs an independently verified scheduled wake, or an explicitly approved always-on configuration change considered separately; this candidate does not change compute settings.

## Deploy

**Review gate:** This candidate automatically removes expired source data and unapproved history after startup. Review [the retention plan](../docs/standard-mode-retention.md), the production replica/rollback procedure and a monitored independent wake compatible with scale-to-zero. Only then explicitly export `YTIQ_RETENTION_ROLLOUT_APPROVED=1` and `YTIQ_RETENTION_WAKE_VERIFIED=1`. Without both flags the script refuses before any cloud operation.

```bash
export YTIQ_PROJECT=your-project-id
export YTIQ_ADMIN_EMAIL=you@example.com
just deploy
```

The first run enables the APIs and creates the service account, bucket and empty secrets, then stops to ask for a password. Set it and your keys, then deploy again:

```bash
just secret admin-password       # at least 12 characters
just secret youtube-api-key
just secret supadata-api-key     # optional, for transcripts
just deploy
```

Then sign in, open **Settings > Claude**, make a token and run the `claude mcp add` command it shows.

Region defaults to `europe-west2`. Set `YTIQ_REGION` to change it.

## Invariants

- **Max instances is 1.** SQLite and Litestream need exactly one writer. Never raise it. The login rate limit is also kept in that one instance's memory.
- During a deploy, the old and new revisions overlap for a few seconds. A write made to the old one in that window can be lost. Avoid editing while a deploy runs.
- A hard kill loses at most about one second of writes. A normal stop (SIGTERM) syncs first.
- Cached avatars are not backed up. They download again when needed.
- `deploy.sh` refuses to deploy without an `admin-password`, so the public service always has an account.

## Try the container locally

```bash
docker build -t ytiq .
docker run --rm -p 8080:8080 -v "$PWD/data/replica:/replica" \
  -e LITESTREAM_REPLICA_URL=file:///replica/ytiq.db \
  -e YTIQ_ADMIN_EMAIL=you@example.com -e YTIQ_ADMIN_PASSWORD=choose-a-long-one ytiq
```
