# Foundry AI 2.0 - single container: FastAPI backend serving the built React frontend.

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
    FOUNDRY_DEMO_DIR=/app/data/demo \
    FOUNDRY_EVALUATION_DIR=/app/data/evaluation \
    FOUNDRY_EVALUATION_RESULTS_DIR=/tmp/foundry/evaluation \
    PORT=8080
WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY backend/app backend/app
COPY data/demo data/demo
COPY data/evaluation/reference data/evaluation/reference
COPY --from=web /app/frontend/dist frontend/dist
RUN useradd --create-home --uid 10001 foundry && mkdir -p /tmp/foundry && chown -R foundry /tmp/foundry
USER foundry
WORKDIR /app/backend
EXPOSE 8080
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips='*'"]
