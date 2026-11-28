# deploy

Runs ytiq on Google Cloud Run for one person, behind Google sign-in.

## How it works

- **One container** (`Dockerfile` at the repo root): the UI is built with pnpm and served by FastAPI, the same as running ytiq locally.
- **Database**: SQLite lives on the container's disk, which is wiped when the instance stops. [Litestream](https://litestream.io) copies every write to a Cloud Storage bucket about once a second, and `entrypoint.sh` restores the file from the bucket when an instance starts.
- **Sign-in**: Identity-Aware Proxy (IAP). Only the account in `YTIQ_IAP_MEMBER` gets through. ytiq itself has no login.
- **Keys**: Secret Manager secrets `youtube-api-key`, `supadata-api-key` and `anthropic-api-key`, passed in as environment variables. A key saved in the app's Settings still wins.
- **Cost**: min 0 instances, so it scales to zero when idle. CPU stays on while an instance is up so a refresh can finish in the background.

## Deploy

```bash
export YTIQ_PROJECT=your-project-id
export YTIQ_IAP_MEMBER=user:you@example.com   # or group:..., domain:...
just deploy
```

The first run enables the APIs and creates the service account, bucket and empty secrets. Then add your keys and deploy again:

```bash
just secret youtube-api-key
just secret anthropic-api-key
just secret supadata-api-key
just deploy
```

Region defaults to `europe-west2`. Set `YTIQ_REGION` to change it.

## Invariants

- **Max instances is 1.** SQLite and Litestream need exactly one writer. Never raise it.
- During a deploy, the old and new revisions overlap for a few seconds. A write made to the old one in that window can be lost. Avoid editing while a deploy runs.
- A hard kill loses at most about one second of writes. A normal stop (SIGTERM) syncs first.
- Cached avatars are not backed up. They download again when needed.

## Use the hosted data from Claude

`ytiq pull` restores the bucket's latest backup to `~/.ytiq/hosted.db` on your machine, and `ytiq mcp --hosted` reads it. Needs Litestream v0.3.x or v0.5.7+ locally and `gcloud auth application-default login`. Board writes from Claude are refused on the copy. See the root README.

## Try the container locally

```bash
docker build -t ytiq .
docker run --rm -p 8080:8080 -v "$PWD/data/replica:/replica" \
  -e LITESTREAM_REPLICA_URL=file:///replica/ytiq.db ytiq
```
