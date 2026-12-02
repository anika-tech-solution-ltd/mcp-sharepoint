#!/usr/bin/env bash
# One-time Google Cloud setup for mcp-sharepoint. Safe to re-run (idempotent).
#
#   1. enables the required APIs
#   2. creates a dedicated runtime service account (no project-level roles)
#   3. creates the two Secret Manager secrets and stores the Graph client id / secret
#      (values are read from the terminal - never passed as arguments or written to disk)
#   4. grants the runtime service account access to ONLY those two secrets
#
# Usage: scripts/gcp/setup.sh            (reads scripts/gcp/config.env)
#        scripts/gcp/setup.sh --rotate   (adds a new secret version, e.g. after rotating the client secret)
set -euo pipefail
cd "$(dirname "$0")"
[ -f config.env ] || { echo "Create scripts/gcp/config.env from config.env.example first" >&2; exit 1; }
# shellcheck disable=SC1091
source config.env
ROTATE="${1:-}"
SA_EMAIL="${RUNTIME_SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"

echo "==> Project ${PROJECT_ID}"
gcloud config set project "$PROJECT_ID" >/dev/null

echo "==> Enabling APIs"
gcloud services enable run.googleapis.com secretmanager.googleapis.com \
  artifactregistry.googleapis.com cloudbuild.googleapis.com

echo "==> Runtime service account ${SA_EMAIL}"
if ! gcloud iam service-accounts describe "$SA_EMAIL" >/dev/null 2>&1; then
  gcloud iam service-accounts create "$RUNTIME_SA_NAME" \
    --display-name="mcp-sharepoint Cloud Run runtime"
fi

store_secret() {
  local name="$1" prompt="$2" value
  if gcloud secrets describe "$name" >/dev/null 2>&1; then
    if [ "$ROTATE" != "--rotate" ]; then
      echo "    secret ${name} exists (use --rotate to add a new version)"
      return
    fi
  else
    gcloud secrets create "$name" --replication-policy=automatic >/dev/null
    echo "    created secret ${name}"
  fi
  read -r -s -p "    ${prompt}: " value; echo
  [ -n "$value" ] || { echo "empty value, aborting" >&2; exit 1; }
  printf '%s' "$value" | gcloud secrets versions add "$name" --data-file=- >/dev/null
  unset value
  echo "    stored new version of ${name}"
}

echo "==> Secrets"
store_secret "$SECRET_CLIENT_ID" "Graph app (client) id"
store_secret "$SECRET_CLIENT_SECRET" "Graph client secret value"

echo "==> Granting ${SA_EMAIL} access to the two secrets only"
for s in "$SECRET_CLIENT_ID" "$SECRET_CLIENT_SECRET"; do
  gcloud secrets add-iam-policy-binding "$s" \
    --member="serviceAccount:${SA_EMAIL}" --role=roles/secretmanager.secretAccessor >/dev/null
done

echo "Done. Next: scripts/gcp/deploy.sh"
