# Live MCP on the hosted app, with sign-in

Status: accepted, 2026-11-29. Replaces `2026-11-28-pull-hosted-data.md` and the
transport and hosted-copy parts of `2026-11-28-mcp-server.md`. The tools in
that spec stay as they are unless this one says otherwise.

## Context

The MCP server reads a SQLite file on the creator's Mac over stdio. The real
data lives in the Cloud Run container, behind Google sign-in (IAP). To use it,
`ytiq pull` copies the database down with Litestream, so the data goes stale
between pulls, board writes are refused, and the Mac needs Litestream and a
Google Cloud sign-in. That is the wrong shape: MCP should talk to the running
app.

The data is public YouTube stats plus the creator's boards, so it is not
sensitive. What needs guarding is what costs money or can be broken: the
Supadata key (transcripts cost credits), the YouTube quota, and writes
(untracking channels, deleting boards).

Analyze (Supadata transcript, then a Claude breakdown on the server) is
redundant once Claude reads ytiq over MCP: the Claude in the client is the
analyst, and it sees the rest of the data. The transcript is the one part
Claude can't get on its own.

## Goals

- Claude Code connects to the hosted app over HTTP at `/mcp` and reads live
  data. Board writes work.
- The app is public on the internet, with email and password sign-in for the
  web app and bearer tokens for MCP.
- Users are stored in a table, so more accounts can be added later. One
  default account is created from the environment.
- Remove Analyze, the Claude key, `ytiq pull`, hosted mode and the stdio
  transport.

## Out of scope

- OAuth for claude.ai or Claude Desktop connectors. They need an OAuth flow,
  not a fixed header. Possible later; the users table is the base for it.
- Sign-up, password reset, roles. Accounts are made from the command line.
- Dropping the `video_analyses` table from existing databases. New databases
  don't create it; old rows stay, unused, so nothing paid for is destroyed.

## Design

### Accounts

New tables:

```sql
users      (id INTEGER PK, email TEXT NOT NULL UNIQUE COLLATE NOCASE,
            password_hash TEXT NOT NULL, created_at TEXT NOT NULL)
sessions   (token_hash TEXT PK, user_id → users ON DELETE CASCADE,
            created_at TEXT NOT NULL, expires_at TEXT NOT NULL)
api_tokens (id INTEGER PK, user_id → users ON DELETE CASCADE, name TEXT NOT NULL,
            token_hash TEXT NOT NULL UNIQUE, prefix TEXT NOT NULL,
            created_at TEXT NOT NULL, last_used_at TEXT)
```

- Passwords: `hashlib.scrypt` (n=2^14, r=8, p=1, 16-byte salt), stored as
  `scrypt$n$r$p$salt_hex$hash_hex`. Checked with `hmac.compare_digest`. A
  login for an unknown email still hashes once, so timing doesn't reveal
  which emails exist.
- Session and API tokens are 32 random bytes (`secrets.token_urlsafe`). Only
  their SHA-256 is stored. API tokens start `ytiq_`; `prefix` keeps the first
  12 characters so the UI can tell them apart.
- Default account: on startup, if `YTIQ_ADMIN_EMAIL` and
  `YTIQ_ADMIN_PASSWORD` are set, the account is created, or its password is
  reset if it no longer matches. Changing the secret and redeploying changes
  the password.
- `ytiq user add EMAIL` creates an account or sets its password, asking for
  the password twice. Minimum 12 characters. This is how a local install gets
  its first account.

### Sign-in (web)

- `POST /api/auth/login {email, password}`: on success, a session row and a
  `ytiq_session` cookie: HttpOnly, SameSite=Lax, Path=/, 30 days, Secure when
  the request came over HTTPS (`X-Forwarded-Proto` on Cloud Run).
- `POST /api/auth/logout` deletes the session row and the cookie.
- `GET /api/auth/me` returns `{email}`, or 401 with `{detail, has_users}` so
  the login page can say "run `ytiq user add`" on a fresh install.
- Every other `/api/*` route needs a valid, unexpired session (401 otherwise).
  SameSite=Lax plus JSON bodies is the CSRF defence: a cross-site form can't
  send the cookie on a POST, and a cross-site fetch can't send JSON without
  a CORS preflight, which the app never allows.
- Guessing: at most 10 attempts per email per 15 minutes, kept in memory
  (one instance). Each attempt counts before the password is checked, so a
  parallel burst can't slip past; a good password clears the count. Over the
  limit: 429. IP addresses are not used, because behind Cloud Run's proxy
  they can be spoofed. The cost: anyone who knows the email can lock it out
  for 15 minutes at a time. Junk emails count against nothing real, so there
  is no total cap. At most 4 scrypt hashes run at once (about 16 MB each).
- A new password deletes the account's web sessions. MCP tokens stay until
  revoked in Settings.
- Every response has `X-Frame-Options: DENY` and `frame-ancestors 'none'`,
  so other sites can't frame the app.
- Deployed, startup refresh skips channels refreshed in the last 24 hours,
  because anyone can wake the service.
- The SPA files (`/`, `/assets/*`) are public. They hold no data.

### MCP over HTTP

- The MCP server is mounted in the FastAPI app at `/mcp`, using the SDK's
  streamable HTTP transport, stateless, with JSON responses. Its session
  manager runs inside the app's lifespan.
- Every `/mcp` request needs `Authorization: Bearer <api token>`. Missing or
  wrong: 401 with `WWW-Authenticate: Bearer`. A good token updates
  `last_used_at`.
- DNS rebinding protection is off: it guards unauthenticated local servers,
  and every request here needs a token a rebinding page doesn't have.
- Connect: `claude mcp add --transport http ytiq https://<service>/mcp
  --header "Authorization: Bearer <token>"`. The Settings page shows this
  line with the real URL and token.
- Tokens API (session required): `GET /api/tokens`, `POST /api/tokens
  {name}` (answers once with the full token), `DELETE /api/tokens/{id}`.

### Tool changes

- New `get_transcript(video_id)`: the stored transcript, or fetched from
  Supadata, stored, then returned. Each video is paid for once. One fetch per
  video at a time. Returns `{video_id, title, transcript, status:
  "stored"|"none", fetched_now}`. No Supadata key: ToolError saying to add it
  in Settings. Annotations: not read-only, idempotent, open world.
- `get_video`: drops `analysis` and `include_transcript`. Keeps
  `transcript_status` (stored / none / not_fetched).
- `status`: drops `db_path`, `source` and the `analyses` count; adds a
  `transcripts` count.
- `create_board`, `save_to_board`: no hosted refusal; they write the live
  database.
- Server instructions: drop the hosted-copy text; mention `get_transcript`
  and its cost.

### Removed

- `ytiq/analysis.py`, `POST /api/videos/{id}/analysis`, `stored_analysis`,
  the `anthropic` dependency, `anthropic_api_key`, `ANALYSIS_MODEL`,
  `analyze_configured`, the Analyze UI and the Claude key guide.
- `ytiq/pull.py`, `ytiq pull`, `ytiq mcp` (stdio), `--hosted`,
  `HOSTED_DB_PATH`, the pull spec and its tests.

### Web UI

- A login page (email, password) shown whenever `/api/auth/me` is 401. Any
  401 from the API sends you back to it.
- Sidebar footer: the signed-in email and Sign out.
- Settings: YouTube key; Transcripts (Supadata key, used by `get_transcript`);
  Claude connection (create a token, copy the `claude mcp add` line once,
  list and revoke tokens).
- Setup: two steps, Connect YouTube and Add channels.

### Deploy

- `--allow-unauthenticated --no-iap`. The IAP bindings go.
- Secrets: `youtube-api-key`, `supadata-api-key`, `admin-password`. Env:
  `YTIQ_ADMIN_EMAIL` from the deployer's environment.
- `YTIQ_IAP_MEMBER` is replaced by `YTIQ_ADMIN_EMAIL`.

## Risks

- A leaked MCP token gives full read and write access, including spending
  Supadata credits. Mitigation: revoke it in Settings; it stops working at
  once.
- A public login page invites guessing. Mitigation: the rate limits above
  and a 12-character minimum.
- The SDK's HTTP transport is new to this app. Mitigation: a test drives
  `/mcp` over real HTTP with a token.

## Acceptance criteria

1. With no session, every `/api/*` route but login and me answers 401, and
   `/mcp` answers 401 without a valid bearer token.
2. Logging in with the default account sets a cookie that opens the API;
   logging out ends it.
3. An 11th failed login for one email within 15 minutes answers 429, even
   with the right password.
4. With a token, an MCP client over HTTP lists the tools and calls
   `search_videos` and `save_to_board` against the live database.
5. `get_transcript` fetches once, then answers from the database; a revoked
   token stops working.
6. No code refers to Analyze, the Claude key, `pull` or hosted mode.
7. The deployed service is public, the web app needs sign-in, and Claude
   Code connects to `/mcp`.

## Test plan

- Auth: password hash round trip; default account created and its password
  reset; login, me, logout; 401 everywhere without a session; expired
  session; rate limit; `ytiq user add`.
- Tokens: create shows the token once; list hides it; revoke.
- MCP: the existing tool tests, in process; one test over HTTP through the
  FastAPI app with and without a token; `get_transcript` with a mock
  Supadata.
