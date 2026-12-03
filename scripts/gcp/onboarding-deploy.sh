#!/usr/bin/env bash
# Deploy the guest onboarding worker as a Cloud Run JOB and run it on a schedule.
# Same container image as the MCP server; only the command differs (mcp-sharepoint onboard run).
#
# Usage: scripts/gcp/onboarding-deploy.sh            (reads scripts/gcp/config.env)
#        scripts/gcp/onboarding-deploy.sh --run-now  (also starts one execution and waits for it)
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
[ -f "$HERE/config.env" ] || { echo "Create scripts/gcp/config.env from config.env.example first" >&2; exit 1; }
# shellcheck disable=SC1091
source "$HERE/config.env"
RUNTIME_SA="${ONBOARD_SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"
SCHEDULER_SA="${ONBOARD_SCHEDULER_SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"

# '@' delimiter because values contain commas.
ENV_VARS="^@^ONBOARD_ENVIRONMENT=production@ONBOARD_BACKEND=live"
ENV_VARS+="@ONBOARD_SHOPIFY_SHOP=${ONBOARD_SHOPIFY_SHOP}@ONBOARD_SHOPIFY_CLIENT_ID=${ONBOARD_SHOPIFY_CLIENT_ID}"
ENV_VARS+="@ONBOARD_TENANT_ID=${TENANT_ID}@ONBOARD_CLIENT_ID=${REGISTRATION_CLIENT_ID}"
ENV_VARS+="@ONBOARD_CATALOG_SITE_URL=${REGISTRATION_CATALOG_SITE_URL}"
ENV_VARS+="@ONBOARD_PHONE_VERIFIED_TAG=${ONBOARD_PHONE_VERIFIED_TAG}"
ENV_VARS+="@ONBOARD_PHONE_VERIFIED_METAFIELD=${ONBOARD_PHONE_VERIFIED_METAFIELD}"
ENV_VARS+="@ONBOARD_INTERNAL_EMAIL_DOMAINS=${ONBOARD_INTERNAL_EMAIL_DOMAINS}"
ENV_VARS+="@ONBOARD_DRY_RUN=${ONBOARD_DRY_RUN}"
SECRETS="ONBOARD_SHOPIFY_CLIENT_SECRET=${ONBOARD_SECRET_SHOPIFY_CLIENT_SECRET}:latest"
SECRETS+=",ONBOARD_CLIENT_CERTIFICATE_PEM=${REGISTRATION_SECRET_CERTIFICATE}:latest"

echo "==> Deploying Cloud Run job ${ONBOARD_JOB_NAME} (${REGION}, dry run: ${ONBOARD_DRY_RUN})"
# --max-retries 0: a failed run is simply picked up by the next scheduled run (the worker is idempotent).
# --parallelism 1 plus the schedule interval > task timeout keeps runs from overlapping.
gcloud run jobs deploy "$ONBOARD_JOB_NAME" \
  --project "$PROJECT_ID" --region "$REGION" \
  --source "$ROOT" \
  --command mcp-sharepoint --args onboard,run \
  --service-account "$RUNTIME_SA" \
  --tasks 1 --parallelism 1 --max-retries 0 --task-timeout 600s \
  --cpu 1 --memory 512Mi \
  --set-env-vars "$ENV_VARS" \
  --set-secrets "$SECRETS" \
  --quiet

echo "==> Scheduler account may start only this job"
gcloud run jobs add-iam-policy-binding "$ONBOARD_JOB_NAME" --project "$PROJECT_ID" --region "$REGION" \
  --member="serviceAccount:${SCHEDULER_SA}" --role=roles/run.invoker >/dev/null

RUN_URI="https://run.googleapis.com/v2/projects/${PROJECT_ID}/locations/${REGION}/jobs/${ONBOARD_JOB_NAME}:run"
SCHED_ARGS=(--location "$REGION" --schedule "$ONBOARD_SCHEDULE" --time-zone "$ONBOARD_TIME_ZONE"
  --uri "$RUN_URI" --http-method POST --oauth-service-account-email "$SCHEDULER_SA")
echo "==> Schedule (${ONBOARD_SCHEDULE}, ${ONBOARD_TIME_ZONE})"
if gcloud scheduler jobs describe "${ONBOARD_JOB_NAME}-schedule" --location "$REGION" >/dev/null 2>&1; then
  gcloud scheduler jobs update http "${ONBOARD_JOB_NAME}-schedule" "${SCHED_ARGS[@]}" --quiet >/dev/null
else
  gcloud scheduler jobs create http "${ONBOARD_JOB_NAME}-schedule" "${SCHED_ARGS[@]}" --quiet >/dev/null
fi

if [ "${1:-}" = "--run-now" ]; then
  echo "==> Running once now"
  gcloud run jobs execute "$ONBOARD_JOB_NAME" --project "$PROJECT_ID" --region "$REGION" --wait
fi

cat <<MSG

Deployed. The job runs on schedule "${ONBOARD_SCHEDULE}".
  Run now : gcloud run jobs execute ${ONBOARD_JOB_NAME} --region ${REGION} --wait
  Logs    : gcloud logging read 'resource.type="cloud_run_job" AND resource.labels.job_name="${ONBOARD_JOB_NAME}" AND jsonPayload.event="onboarding_customer"' --limit 50
  Pause   : gcloud scheduler jobs pause ${ONBOARD_JOB_NAME}-schedule --location ${REGION}
MSG
