#!/usr/bin/env bash
# Build from source with Cloud Build and deploy to Cloud Run.
# Secrets are mounted from Secret Manager as env vars; nothing secret is passed on the command line.
#
# Usage: scripts/gcp/deploy.sh            (reads scripts/gcp/config.env)
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
[ -f "$HERE/config.env" ] || { echo "Create scripts/gcp/config.env from config.env.example first" >&2; exit 1; }
# shellcheck disable=SC1091
source "$HERE/config.env"
SA_EMAIL="${RUNTIME_SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"
PROJECT_NUMBER="$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')"

# Values contain commas, so use '@' as the gcloud list delimiter (the ^@^ prefix).
env_vars() {
  local public_url="$1" hosts="$2"
  printf '^@^'
  printf '%s' \
    "MCPSP_ENVIRONMENT=production@MCPSP_BACKEND=graph@MCPSP_AUTH_MODE=entra" \
    "@MCPSP_TENANT_ID=${TENANT_ID}" \
    "@MCPSP_AUTH_AUDIENCE=${AUTH_AUDIENCE}@MCPSP_AUTH_SCOPE=${AUTH_SCOPE}" \
    "@MCPSP_ALLOWED_EMAIL_DOMAINS=${ALLOWED_EMAIL_DOMAINS}" \
    "@MCPSP_ALLOWED_CLIENT_APP_IDS=${ALLOWED_CLIENT_APP_IDS}" \
    "@MCPSP_ALLOWED_ORIGINS=${ALLOWED_ORIGINS}" \
    "@MCPSP_ALLOWED_HOSTS=${hosts}" \
    "@MCPSP_PUBLIC_BASE_URL=${public_url}" \
    "@MCPSP_ENABLE_CONSOLE=${ENABLE_CONSOLE}" \
    "@MCPSP_REGISTRATION_ENABLED=${REGISTRATION_ENABLED:-false}" \
    "@MCPSP_REGISTRATION_CLIENT_ID=${REGISTRATION_CLIENT_ID:-}" \
    "@MCPSP_REGISTRATION_CATALOG_SITE_URL=${REGISTRATION_CATALOG_SITE_URL:-}" \
    "@MCPSP_REGISTRATION_SITES=${REGISTRATION_SITES:-}" \
    "@MCPSP_REGISTRATION_BLOCKED_EMAIL_DOMAINS=${REGISTRATION_BLOCKED_EMAIL_DOMAINS:-}" \
    "@MCPSP_LIST_WRITE_ENABLED=${LIST_WRITE_ENABLED:-false}" \
    "@MCPSP_LIST_WRITE_SITES=${LIST_WRITE_SITES:-}" \
    "@MCPSP_LIST_WRITE_SCHEMA_PATH=${LIST_WRITE_SCHEMA_PATH:-}" \
    "@MCPSP_LIST_WRITE_DELETABLE_LISTS=${LIST_WRITE_DELETABLE_LISTS:-}"
}

SECRETS="MCPSP_GRAPH_CLIENT_ID=${SECRET_CLIENT_ID}:latest,MCPSP_GRAPH_CLIENT_SECRET=${SECRET_CLIENT_SECRET}:latest"
# The write app's certificate is needed by the registration tools and by the list write tools.
if [ "${REGISTRATION_ENABLED:-false}" = "true" ] || [ "${LIST_WRITE_ENABLED:-false}" = "true" ]; then
  SECRETS+=",MCPSP_REGISTRATION_CLIENT_CERTIFICATE_PEM=${REGISTRATION_SECRET_CERTIFICATE}:latest"
fi

echo "==> Deploying ${SERVICE_NAME} to ${REGION} (project ${PROJECT_ID}, registration tools: ${REGISTRATION_ENABLED:-false}, list writes: ${LIST_WRITE_ENABLED:-false})"
# --allow-unauthenticated: Cloud Run IAM only understands Google identities, and MCP clients
# present Entra ID tokens. Access is enforced in the app (Entra token + email domain + origin).
gcloud run deploy "$SERVICE_NAME" \
  --project "$PROJECT_ID" \
  --region "$REGION" \
  --source "$ROOT" \
  --service-account "$SA_EMAIL" \
  --allow-unauthenticated \
  --ingress all \
  --cpu 1 --memory 512Mi --concurrency 40 --timeout 300 \
  --min-instances "$MIN_INSTANCES" --max-instances "$MAX_INSTANCES" \
  --set-env-vars "$(env_vars "${PUBLIC_BASE_URL}" "")" \
  --set-secrets "$SECRETS" \
  --quiet

# A service has two run.app URLs: the legacy hashed one (status.url) and the deterministic
# <service>-<project number>.<region>.run.app. Allow both; prefer the deterministic one as public URL.
LEGACY_URL="$(gcloud run services describe "$SERVICE_NAME" --project "$PROJECT_ID" --region "$REGION" --format='value(status.url)')"
ALL_URLS="$(gcloud run services describe "$SERVICE_NAME" --project "$PROJECT_ID" --region "$REGION" \
  --format='value(metadata.annotations."run.googleapis.com/urls")' | tr -d '[]" ' | tr ',' ' ')"
RUN_URL="$LEGACY_URL"
HOSTS=""
for u in $LEGACY_URL $ALL_URLS; do
  h="${u#https://}"
  case ",${HOSTS}," in *",${h},"*) ;; *) HOSTS="${HOSTS:+${HOSTS},}${h}" ;; esac
  case "$u" in *"-${PROJECT_NUMBER:-none}."*) RUN_URL="$u" ;; esac
done
PUBLIC_URL="${PUBLIC_BASE_URL:-$RUN_URL}"
if [ -n "$PUBLIC_BASE_URL" ]; then HOSTS="${HOSTS},${PUBLIC_BASE_URL#https://}"; fi

echo "==> Pinning public URL and Host allowlist (${HOSTS})"
gcloud run services update "$SERVICE_NAME" --project "$PROJECT_ID" --region "$REGION" \
  --update-env-vars "$(env_vars "$PUBLIC_URL" "$HOSTS")" --quiet >/dev/null

cat <<EOF

Deployed.
  MCP endpoint : ${PUBLIC_URL}/mcp
  Health       : ${PUBLIC_URL}/health
  Test console : ${PUBLIC_URL}/console/   (if ENABLE_CONSOLE=true)

Smoke test:
  python scripts/get_token.py --tenant ${TENANT_ID} --client-id <client-app-id> --scope ${AUTH_AUDIENCE}/${AUTH_SCOPE} --out token.txt
  scripts/smoke-test.sh ${PUBLIC_URL} token.txt
EOF
