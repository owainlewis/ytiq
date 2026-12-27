#!/usr/bin/env bash
# Set up (first run) and deploy ytiq to Cloud Run as a public service with its own sign-in.
# Safe to run again: each step skips what already exists.
#
#   YTIQ_PROJECT=my-project YTIQ_ADMIN_EMAIL=me@example.com deploy/deploy.sh
#
# YTIQ_ADMIN_EMAIL is the default account. Its password is the admin-password secret:
# set it first with `just secret admin-password`.
set -euo pipefail

# This revision intentionally deletes expired external data. The owner must
# review replica/WAL cleanup, rollback and independently verified retention wakes.
if [[ "${YTIQ_RETENTION_ROLLOUT_APPROVED:-}" != 1 ]]; then
  echo "Retention rollout not approved. Review docs/standard-mode-retention.md before deploying." >&2
  exit 1
fi
# The existing scale-to-zero configuration needs a separate verified wake.
if [[ "${YTIQ_RETENTION_WAKE_VERIFIED:-}" != 1 ]]; then
  echo "No verified independent retention wake. Review docs/standard-mode-retention.md." >&2
  exit 1
fi

PROJECT="${YTIQ_PROJECT:?set YTIQ_PROJECT}"
ADMIN_EMAIL="${YTIQ_ADMIN_EMAIL:?set YTIQ_ADMIN_EMAIL, the email you sign in with}"
REGION="${YTIQ_REGION:-europe-west2}"
SERVICE=ytiq
BUCKET="${PROJECT}-ytiq-db"
SA="ytiq-run@${PROJECT}.iam.gserviceaccount.com"
BUILD_SA="ytiq-build@${PROJECT}.iam.gserviceaccount.com"
# Secret name -> environment variable ytiq reads.
SECRETS=(youtube-api-key:YOUTUBE_API_KEY supadata-api-key:SUPADATA_API_KEY admin-password:YTIQ_ADMIN_PASSWORD)

g() { gcloud --project "$PROJECT" --quiet "$@"; }

echo "==> Enabling APIs"
g services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com \
  secretmanager.googleapis.com storage.googleapis.com \
  cloudresourcemanager.googleapis.com

echo "==> Service accounts"
g iam service-accounts describe "$SA" >/dev/null 2>&1 \
  || g iam service-accounts create ytiq-run --display-name "ytiq on Cloud Run"
# Builds run as their own account. The default compute account often has no roles.
g iam service-accounts describe "$BUILD_SA" >/dev/null 2>&1 \
  || g iam service-accounts create ytiq-build --display-name "ytiq image builds"
g projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$BUILD_SA" \
  --role roles/run.builder --condition None >/dev/null

echo "==> Database bucket gs://$BUCKET"
g storage buckets describe "gs://$BUCKET" >/dev/null 2>&1 \
  || g storage buckets create "gs://$BUCKET" --location "$REGION" --uniform-bucket-level-access --public-access-prevention
g storage buckets add-iam-policy-binding "gs://$BUCKET" \
  --member "serviceAccount:$SA" --role roles/storage.objectAdmin >/dev/null

echo "==> Secrets"
secret_flags=()
for pair in "${SECRETS[@]}"; do
  name="${pair%%:*}" env="${pair##*:}"
  g secrets describe "$name" >/dev/null 2>&1 || g secrets create "$name" --replication-policy automatic
  g secrets add-iam-policy-binding "$name" --member "serviceAccount:$SA" \
    --role roles/secretmanager.secretAccessor >/dev/null
  # Only pass secrets that have a value. Add one with: just secret <name>
  if [[ -n "$(g secrets versions list "$name" --filter state:ENABLED --limit 1 --format 'value(name)')" ]]; then
    secret_flags+=("$env=$name:latest")
    echo "    $name: set"
    # ytiq refuses to start with a shorter password, which would fail the deploy after the build.
    if [[ "$name" == admin-password ]] && (( $(g secrets versions access latest --secret "$name" | wc -c) < 12 )); then
      echo "admin-password is shorter than 12 characters. Set a longer one: just secret admin-password" >&2
      exit 1
    fi
  else
    echo "    $name: empty (skipped)"
    if [[ "$name" == admin-password ]]; then
      echo "The app is public, so it needs a password first. Run: just secret admin-password" >&2
      exit 1
    fi
  fi
done

echo "==> Deploying (Cloud Build builds the Dockerfile)"
args=(
  --source . --region "$REGION" --service-account "$SA"
  --build-service-account "projects/$PROJECT/serviceAccounts/$BUILD_SA"
  # Public: ytiq checks a session cookie on /api and a bearer token on /mcp.
  # --no-invoker-iam-check rather than --allow-unauthenticated: it needs no allUsers
  # binding, which orgs with domain-restricted sharing refuse.
  --no-invoker-iam-check --no-iap
  # One instance only: SQLite has one writer. Scale to zero when idle.
  # The separately verified retention wake is required before this deploy.
  --min-instances 0 --max-instances 1
  # Keep CPU on between requests for the hourly maintenance sweep.
  --no-cpu-throttling
  --cpu 1 --memory 512Mi --execution-environment gen2
  # Standard mode disables startup auto-refresh; legacy config remains for review.
  --set-env-vars "LITESTREAM_REPLICA_URL=gcs://$BUCKET/ytiq.db,YTIQ_ADMIN_EMAIL=$ADMIN_EMAIL,YTIQ_STARTUP_SKIP_HOURS=24,YTIQ_RETENTION_ROLLOUT_APPROVED=1"
)
args+=(--set-secrets "$(IFS=,; echo "${secret_flags[*]}")")
g beta run deploy "$SERVICE" "${args[@]}"

echo
url="$(g run services describe "$SERVICE" --region "$REGION" --format 'value(status.url)')"
echo "ytiq is live at: $url"
echo "Sign in as $ADMIN_EMAIL, then make a Claude token in Settings. MCP is at $url/mcp"
