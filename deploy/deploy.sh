#!/usr/bin/env bash
# Set up (first run) and deploy ytiq to Cloud Run behind Google sign-in (IAP).
# Safe to run again: each step skips what already exists.
#
#   YTIQ_PROJECT=my-project YTIQ_IAP_MEMBER=user:me@example.com deploy/deploy.sh
#
# YTIQ_IAP_MEMBER is who may sign in: user:<email>, group:<email> or domain:<domain>.
set -euo pipefail

PROJECT="${YTIQ_PROJECT:?set YTIQ_PROJECT}"
MEMBER="${YTIQ_IAP_MEMBER:?set YTIQ_IAP_MEMBER, e.g. user:me@example.com}"
REGION="${YTIQ_REGION:-europe-west2}"
SERVICE=ytiq
BUCKET="${PROJECT}-ytiq-db"
SA="ytiq-run@${PROJECT}.iam.gserviceaccount.com"
BUILD_SA="ytiq-build@${PROJECT}.iam.gserviceaccount.com"
# Secret name -> environment variable ytiq reads.
SECRETS=(youtube-api-key:YOUTUBE_API_KEY supadata-api-key:SUPADATA_API_KEY anthropic-api-key:ANTHROPIC_API_KEY)

g() { gcloud --project "$PROJECT" --quiet "$@"; }

echo "==> Enabling APIs"
g services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com \
  secretmanager.googleapis.com iap.googleapis.com storage.googleapis.com \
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
  else
    echo "    $name: empty (skipped)"
  fi
done

echo "==> Deploying (Cloud Build builds the Dockerfile)"
args=(
  --source . --region "$REGION" --service-account "$SA"
  --build-service-account "projects/$PROJECT/serviceAccounts/$BUILD_SA"
  --no-allow-unauthenticated --iap
  # One instance only: SQLite has one writer. Scale to zero when idle.
  --min-instances 0 --max-instances 1
  # Keep CPU on between requests so a refresh can finish in the background.
  --no-cpu-throttling
  --cpu 1 --memory 512Mi --execution-environment gen2
  --set-env-vars "LITESTREAM_REPLICA_URL=gcs://$BUCKET/ytiq.db"
)
if ((${#secret_flags[@]})); then
  args+=(--set-secrets "$(IFS=,; echo "${secret_flags[*]}")")
else
  args+=(--clear-secrets)
fi
g beta run deploy "$SERVICE" "${args[@]}"

echo "==> Google sign-in for $MEMBER"
number="$(g projects describe "$PROJECT" --format 'value(projectNumber)')"
g beta services identity create --service iap.googleapis.com >/dev/null
g run services add-iam-policy-binding "$SERVICE" --region "$REGION" \
  --member "serviceAccount:service-${number}@gcp-sa-iap.iam.gserviceaccount.com" --role roles/run.invoker >/dev/null
g beta iap web add-iam-policy-binding --resource-type cloud-run --service "$SERVICE" --region "$REGION" \
  --member "$MEMBER" --role roles/iap.httpsResourceAccessor >/dev/null

echo
echo "ytiq is live at: $(g run services describe "$SERVICE" --region "$REGION" --format 'value(status.url)')"
