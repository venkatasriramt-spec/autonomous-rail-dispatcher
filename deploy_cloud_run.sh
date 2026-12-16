#!/usr/bin/env bash
# ==============================================================================
# Deploy Full-Stack Autonomous Railway Traffic Management Platform to Cloud Run
# Bundles React 19 Frontend + Python 3.12 Backend (Pure-Python RailSimulator + PyTorch + WebSockets)
# ==============================================================================
set -euo pipefail

SERVICE_NAME="${1:-railway-platform}"
REGION="${2:-us-central1}"
PROJECT_ID="$(gcloud config get-value project 2>/dev/null || echo '')"

if [ -z "$PROJECT_ID" ]; then
    echo "Error: No active GCP project configured. Run 'gcloud config set project <PROJECT_ID>' first."
    exit 1
fi

echo "=========================================================="
echo " Deploying Full-Stack Railway Platform to Google Cloud Run "
echo "=========================================================="
echo " Project:       $PROJECT_ID"
echo " Service Name:  $SERVICE_NAME"
echo " Region:        $REGION"
echo " Source:        $(pwd)"
echo " Resources:     4 vCPUs / 8 GiB RAM (Gen2, Always Allocated, Autoscaling 1..4 Instances)"
echo "=========================================================="

echo "--> Enabling required APIs (Cloud Run, Cloud Build, Artifact Registry)..."
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com --project="$PROJECT_ID"

echo "--> Building full-stack container and deploying to Cloud Run..."
gcloud run deploy "$SERVICE_NAME" \
  --source . \
  --project "$PROJECT_ID" \
  --region "$REGION" \
  --platform managed \
  --allow-unauthenticated \
  --quiet \
  --cpu 4 \
  --memory 8Gi \
  --execution-environment gen2 \
  --no-cpu-throttling \
  --cpu-boost \
  --min-instances 1 \
  --max-instances 4 \
  --concurrency 80 \
  --timeout 3600 \
  --session-affinity \
  --set-env-vars SIM_DAY=mon,SIM_MODEL=hybrid_ai,CORS_ORIGINS="*"

SERVICE_URL=$(gcloud run services describe "$SERVICE_NAME" --project "$PROJECT_ID" --region "$REGION" --format 'value(status.url)')

echo ""
echo "=========================================================="
echo " Full-Stack Platform Deployed Successfully!"
echo "=========================================================="
echo " Web Application URL:   $SERVICE_URL/"
echo " Simulation Studio:     $SERVICE_URL/simulation"
echo " Timetable Explorer:    $SERVICE_URL/query"
echo " Architecture & Stats:  $SERVICE_URL/about"
echo " Swagger API Docs:      $SERVICE_URL/docs"
echo " Liveness Health Check: $SERVICE_URL/health"
echo " WebSocket Telemetry:   wss://${SERVICE_URL#https://}/ws/telemetry"
echo "=========================================================="
