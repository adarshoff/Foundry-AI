# Foundry AI 3.0 - single container: FastAPI backend serving the built React frontend.

# ---- Frontend build ----
FROM node:24-slim AS web
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# ---- Runtime ----
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    FOUNDRY_ENVIRONMENT=production \
    FOUNDRY_DATA_DIR=/tmp/foundry \
    FOUNDRY_FRONTEND_DIST=/app/frontend/dist \
    FOUNDRY_SAMPLES_DIR=/app/data/samples     FOUNDRY_BENCHMARKS_DIR=/app/data/benchmarks     FOUNDRY_MODEL_CACHE_DIR=/app/model_cache     FOUNDRY_JOB_MODE=thread \
    FOUNDRY_EVALUATION_DIR=/app/data/evaluation \
    FOUNDRY_EVALUATION_RESULTS_DIR=/tmp/foundry/evaluation \
    PORT=8080
WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
# Bake the ImageNet backbone weights into the image (no download at request time).
RUN python -c "import torch, torchvision; torch.hub.set_dir('/app/model_cache'); torchvision.models.resnet18(weights=torchvision.models.ResNet18_Weights.IMAGENET1K_V1)"
COPY backend/app backend/app
COPY data/samples data/samples
# Benchmark manifests and documents only; public image data is fetched separately (licence) - see .dockerignore.
COPY data/benchmarks data/benchmarks
COPY data/evaluation/reference data/evaluation/reference
COPY --from=web /app/frontend/dist frontend/dist
RUN useradd --create-home --uid 10001 foundry && mkdir -p /tmp/foundry && chown -R foundry /tmp/foundry
USER foundry
WORKDIR /app/backend
EXPOSE 8080
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips='*'"]
