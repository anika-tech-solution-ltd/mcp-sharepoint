#!/usr/bin/env bash
# One-time Google Cloud setup for mcp-sharepoint. Safe to re-run (idempotent).
#
#   1. enables the required APIs
#   2. creates a dedicated runtime service account (no project-level roles)
#   3. creates the two Secret Manager secrets and stores the Graph client id / secret
#      (values are read from the terminal - never passed as arguments or written to disk)
#   4. if REGISTRATION_ENABLED=true: stores the write app's certificate (PEM file written by
#      scripts/entra/register-write-app.ps1) as a third secret
#   5. grants the runtime service account access to ONLY those secrets
#
# Usage: scripts/gcp/setup.sh [--rotate] [path/to/registration-cert.pem]
#        --rotate adds new secret versions, e.g. after rotating the client secret or certificate
set -euo pipefail
cd "$(dirname "$0")"
[ -f config.env ] || { echo "Create scripts/gcp/config.env from config.env.example first" >&2; exit 1; }
# shellcheck disable=SC1091
source config.env
ROTATE=""
PEM="../entra/registration-cert.pem"
for arg in "$@"; do
  case "$arg" in
    --rotate) ROTATE="--rotate" ;;
    *) PEM="$arg" ;;
  esac
done
SA_EMAIL="${RUNTIME_SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"

# config.env holds secret NAMES; the values are typed in below. Catch a value pasted by mistake.
case "$PROJECT_ID" in ""|your-*) echo "Set PROJECT_ID in scripts/gcp/config.env" >&2; exit 1 ;; esac
for name in "$SECRET_CLIENT_ID" "$SECRET_CLIENT_SECRET" "${REGISTRATION_SECRET_CERTIFICATE:-x}"; do
  if [[ ! "$name" =~ ^[A-Za-z][A-Za-z0-9_-]{0,254}$ ]] || [[ "$name" =~ ^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}- ]]; then
    echo "SECRET_* in config.env must be secret NAMES (e.g. mcp-sharepoint-graph-client-id), not values" >&2
    exit 1
  fi
done

echo "==> Project ${PROJECT_ID}"
gcloud config set project "$PROJECT_ID" >/dev/null
if [ "$(gcloud billing projects describe "$PROJECT_ID" --format='value(billingEnabled)' 2>/dev/null)" != "True" ]; then
  echo "    WARNING: billing does not look enabled on ${PROJECT_ID}; Cloud Run and Cloud Build need it"
fi

echo "==> Enabling APIs"
gcloud services enable run.googleapis.com secretmanager.googleapis.com \
  artifactregistry.googleapis.com cloudbuild.googleapis.com

# deploy.sh builds from source; in new projects that build runs as the Compute Engine default
# service account, which needs the Cloud Run Builder role.
PROJECT_NUMBER="$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')"
BUILD_SA="${PROJECT_NUMBER}-compute@developer.gserviceaccount.com"
if gcloud iam service-accounts describe "$BUILD_SA" >/dev/null 2>&1; then
  echo "==> Granting the build service account roles/run.builder"
  gcloud projects add-iam-policy-binding "$PROJECT_ID" --member="serviceAccount:${BUILD_SA}" \
    --role=roles/run.builder --condition=None >/dev/null \
    || echo "    WARNING: could not grant roles/run.builder to ${BUILD_SA}; deploy.sh may fail to build"
else
  echo "    NOTE: ${BUILD_SA} does not exist yet; if deploy.sh fails with a build permission error,"
  echo "          grant it roles/run.builder once it exists"
fi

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

SECRETS=("$SECRET_CLIENT_ID" "$SECRET_CLIENT_SECRET")
if [ "${REGISTRATION_ENABLED:-false}" = "true" ] || [ "${LIST_WRITE_ENABLED:-false}" = "true" ]; then
  name="$REGISTRATION_SECRET_CERTIFICATE"
  SECRETS+=("$name")
  if gcloud secrets describe "$name" >/dev/null 2>&1 && [ "$ROTATE" != "--rotate" ]; then
    echo "    secret ${name} exists (use --rotate to add a new version)"
  else
    gcloud secrets describe "$name" >/dev/null 2>&1 || gcloud secrets create "$name" --replication-policy=automatic >/dev/null
    [ -f "$PEM" ] || { echo "certificate file not found: $PEM (run scripts/entra/register-write-app.ps1)" >&2; exit 1; }
    grep -q "BEGIN PRIVATE KEY" "$PEM" && grep -q "BEGIN CERTIFICATE" "$PEM" \
      || { echo "$PEM must contain the private key and the certificate" >&2; exit 1; }
    gcloud secrets versions add "$name" --data-file="$PEM" >/dev/null
    echo "    stored the registration certificate in ${name}. Now delete $PEM"
  fi
fi

echo "==> Granting ${SA_EMAIL} access to its secrets only"
for s in "${SECRETS[@]}"; do
  gcloud secrets add-iam-policy-binding "$s" \
    --member="serviceAccount:${SA_EMAIL}" --role=roles/secretmanager.secretAccessor >/dev/null
done

echo "Done. Next: scripts/gcp/deploy.sh"
