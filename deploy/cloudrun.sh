#!/usr/bin/env bash
# Deploy Foundry AI 3.0 to Google Cloud Run.
#
# THIS CREATES BILLABLE RESOURCES (Cloud Build, Artifact Registry, Cloud Run, Cloud Storage,
# Vertex AI usage). Review every step and run it deliberately; nothing here runs automatically.
#
# Usage:  PROJECT_ID=my-project REGION=us-central1 ./deploy/cloudrun.sh
#         PUBLIC=1 ... opens the service to unauthenticated visitors with the public-demo guard on
#         (spend caps, admin-only endpoints; see backend/app/public.py). The admin key is kept in Secret Manager.
set -euo pipefail

: "${PROJECT_ID:?Set PROJECT_ID}"
REGION="${REGION:-us-central1}"
SERVICE="${SERVICE:-foundry-ai}"
BUCKET="${BUCKET:-${PROJECT_ID}-foundry}"
SA_NAME="${SA_NAME:-foundry-run}"
SA="${SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"
MODEL="${GEMINI_MODEL:-gemini-2.5-flash}"
REPO="${REPO:-foundry}"
PUBLIC="${PUBLIC:-0}"
IMAGE="${REGION}-docker.pkg.dev/${PROJECT_ID}/${REPO}/${SERVICE}:$(date +%Y%m%d-%H%M%S)"

gcloud config set project "$PROJECT_ID"

echo "== 1. Enable required APIs"
gcloud services enable run.googleapis.com aiplatform.googleapis.com storage.googleapis.com \
  cloudbuild.googleapis.com artifactregistry.googleapis.com firestore.googleapis.com \
  secretmanager.googleapis.com
gcloud firestore databases describe --database="(default)" >/dev/null 2>&1 || \
  gcloud firestore databases create --location="$REGION" --type=firestore-native

echo "== 2. Least-privilege runtime service account"
gcloud iam service-accounts describe "$SA" >/dev/null 2>&1 || \
  gcloud iam service-accounts create "$SA_NAME" --display-name "Foundry AI Cloud Run runtime"
# Vertex AI inference (Gemini, Gemini Image) and Firestore document access only
gcloud projects add-iam-policy-binding "$PROJECT_ID" --member "serviceAccount:$SA" \
  --role roles/aiplatform.user --condition=None >/dev/null
gcloud projects add-iam-policy-binding "$PROJECT_ID" --member "serviceAccount:$SA" \
  --role roles/datastore.user --condition=None >/dev/null

echo "== 3. Private document bucket (uniform access, public access prevention)"
gcloud storage buckets describe "gs://$BUCKET" >/dev/null 2>&1 || \
  gcloud storage buckets create "gs://$BUCKET" --location "$REGION" \
    --uniform-bucket-level-access --public-access-prevention
# Object access scoped to this bucket only
gcloud storage buckets add-iam-policy-binding "gs://$BUCKET" --member "serviceAccount:$SA" \
  --role roles/storage.objectUser >/dev/null

echo "== 4. Build image with Cloud Build"
gcloud artifacts repositories describe "$REPO" --location "$REGION" >/dev/null 2>&1 || \
  gcloud artifacts repositories create "$REPO" --repository-format docker --location "$REGION"
gcloud builds submit --tag "$IMAGE" .

ACCESS=(--no-allow-unauthenticated)
EXTRA_ENV=""
SECRETS=()
if [ "$PUBLIC" = "1" ]; then
  echo "== 4b. Public demo: admin key in Secret Manager"
  gcloud secrets describe foundry-admin-key >/dev/null 2>&1 || \
    head -c 32 /dev/urandom | base64 | tr -d '/+=\n' | gcloud secrets create foundry-admin-key --data-file=-
  gcloud secrets add-iam-policy-binding foundry-admin-key --member "serviceAccount:$SA" \
    --role roles/secretmanager.secretAccessor >/dev/null
  ACCESS=(--allow-unauthenticated)
  EXTRA_ENV=",FOUNDRY_PUBLIC_MODE=true"
  SECRETS=(--set-secrets "FOUNDRY_ADMIN_KEY=foundry-admin-key:latest")
fi

echo "== 5. Deploy ($([ "$PUBLIC" = "1" ] && echo "public, with the demo guard" || echo "authenticated invocations only"))"
# State lives in Firestore and objects in the private bucket, so instances are stateless.
# Background jobs run in-process: --no-cpu-throttling keeps them running after the response; max-instances 1
# keeps a job and its progress polling on the same warm instance (see docs/LIMITATIONS.md).
gcloud run deploy "$SERVICE" --image "$IMAGE" --region "$REGION" \
  --service-account "$SA" "${ACCESS[@]}" ${SECRETS[@]+"${SECRETS[@]}"} \
  --memory 8Gi --cpu 4 --timeout 900 --concurrency 10 --min-instances 0 --max-instances 1 --no-cpu-throttling \
  --set-env-vars "FOUNDRY_LLM_PROVIDER=vertex,FOUNDRY_GCP_PROJECT=${PROJECT_ID},FOUNDRY_GCP_LOCATION=${REGION},FOUNDRY_GEMINI_MODEL=${MODEL},FOUNDRY_DATABASE_BACKEND=firestore,FOUNDRY_STORAGE_BACKEND=gcs,FOUNDRY_GCS_BUCKET=${BUCKET},FOUNDRY_BENCHMARK_DATA_URI=gs://${BUCKET}/benchmark-data,FOUNDRY_MAX_UPLOAD_MB=15,FOUNDRY_IMAGE_PROVIDER=gemini_image,FOUNDRY_GEMINI_IMAGE_MODEL=${GEMINI_IMAGE_MODEL:-gemini-3.1-flash-image},FOUNDRY_GEMINI_IMAGE_LOCATION=global${EXTRA_ENV}"

URL=$(gcloud run services describe "$SERVICE" --region "$REGION" --format 'value(status.url)')
echo "Deployed: $URL"
if [ "$PUBLIC" = "1" ]; then
  echo "Public demo guard on. Admin key: gcloud secrets versions access latest --secret foundry-admin-key"
fi
echo "Grant viewers access with:"
echo "  gcloud run services add-iam-policy-binding $SERVICE --region $REGION --member user:EMAIL --role roles/run.invoker"
echo "Local authenticated access:  gcloud run services proxy $SERVICE --region $REGION --port 8080"
