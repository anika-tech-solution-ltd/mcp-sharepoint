#!/usr/bin/env bash
# One-time Google Cloud setup for the guest onboarding job. Safe to re-run.
#
#   1. enables Cloud Run, Cloud Scheduler and Secret Manager
#   2. creates a runtime service account (reads two secrets, nothing else) and a scheduler
#      service account (may only start this one job)
#   3. stores the Shopify client secret (typed, hidden) and the Entra certificate PEM (from the
#      file written by scripts/entra/register-onboarding-app.ps1) in Secret Manager
#
# Usage: scripts/gcp/onboarding-setup.sh [path/to/onboarding-cert.pem] [--rotate]
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
[ -f "$HERE/config.env" ] || { echo "Create scripts/gcp/config.env from config.env.example first" >&2; exit 1; }
# shellcheck disable=SC1091
source "$HERE/config.env"
PEM="${1:-$HERE/../entra/onboarding-cert.pem}"
ROTATE="${2:-}"
[ "${1:-}" = "--rotate" ] && { ROTATE="--rotate"; PEM="$HERE/../entra/onboarding-cert.pem"; }
RUNTIME_SA="${ONBOARD_SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"

gcloud config set project "$PROJECT_ID" >/dev/null
echo "==> Enabling APIs"
gcloud services enable run.googleapis.com cloudscheduler.googleapis.com secretmanager.googleapis.com \
  artifactregistry.googleapis.com cloudbuild.googleapis.com

for sa in "$ONBOARD_SA_NAME" "$ONBOARD_SCHEDULER_SA_NAME"; do
  if ! gcloud iam service-accounts describe "${sa}@${PROJECT_ID}.iam.gserviceaccount.com" >/dev/null 2>&1; then
    gcloud iam service-accounts create "$sa" --display-name="guest onboarding (${sa})"
    echo "    created service account ${sa}"
  fi
done

ensure_secret() {  # prints 0 if a new version should be added
  local name="$1"
  if gcloud secrets describe "$name" >/dev/null 2>&1; then
    [ "$ROTATE" = "--rotate" ] && return 0
    echo "    secret ${name} exists (use --rotate to add a new version)" >&2
    return 1
  fi
  gcloud secrets create "$name" --replication-policy=automatic >/dev/null
  echo "    created secret ${name}" >&2
}

echo "==> Secrets"
if ensure_secret "$ONBOARD_SECRET_SHOPIFY_CLIENT_SECRET"; then
  read -r -s -p "    Shopify app client secret: " value; echo
  [ ${#value} -ge 16 ] || { echo "that does not look like a client secret (paste failed?)" >&2; exit 1; }
  printf '%s' "$value" | gcloud secrets versions add "$ONBOARD_SECRET_SHOPIFY_CLIENT_SECRET" --data-file=- >/dev/null
  unset value
  echo "    stored Shopify client secret"
fi
if ensure_secret "$ONBOARD_SECRET_CERTIFICATE"; then
  [ -f "$PEM" ] || { echo "certificate file not found: $PEM (run register-onboarding-app.ps1)" >&2; exit 1; }
  grep -q "BEGIN PRIVATE KEY" "$PEM" && grep -q "BEGIN CERTIFICATE" "$PEM" \
    || { echo "$PEM must contain the private key and the certificate" >&2; exit 1; }
  gcloud secrets versions add "$ONBOARD_SECRET_CERTIFICATE" --data-file="$PEM" >/dev/null
  echo "    stored certificate. Now delete $PEM"
fi

echo "==> Runtime account may read only these two secrets"
for s in "$ONBOARD_SECRET_SHOPIFY_CLIENT_SECRET" "$ONBOARD_SECRET_CERTIFICATE"; do
  gcloud secrets add-iam-policy-binding "$s" \
    --member="serviceAccount:${RUNTIME_SA}" --role=roles/secretmanager.secretAccessor >/dev/null
done
echo "Done. Next: scripts/gcp/onboarding-deploy.sh"
