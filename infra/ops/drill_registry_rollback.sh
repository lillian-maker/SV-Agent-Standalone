#!/usr/bin/env bash
# Local ephemeral registry rollback drill (M3-5 DoD #6 / DEC-M3-04).
# Provenance note: 新写实现，非从生产服务器迁入。
# Uses isolated project `m35-rb-drill` and local registry on 127.0.0.1:15035.
# Never touches infra-* containers or real registries.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
REGISTRY_NAME="${DRILL_REGISTRY_NAME:-m35-rb-registry}"
REGISTRY_PORT="${DRILL_REGISTRY_PORT:-15035}"
REGISTRY_ADDR="127.0.0.1:${REGISTRY_PORT}"
PROJECT="${DRILL_PROJECT:-m35-rb-drill}"
WEB_PORT="${DRILL_WEB_PORT:-18085}"
MCP_PORT="${DRILL_MCP_PORT:-18086}"
WORKDIR="$(mktemp -d -t m35-rb-drill-XXXXXX)"
ENV_FILE="${WORKDIR}/.env"

cleanup() {
  docker compose -p "${PROJECT}" --env-file "${ENV_FILE}" \
    -f "${REPO_ROOT}/infra/docker-compose.prod.yml" --profile local-db \
    down -v --remove-orphans >/dev/null 2>&1 || true
  docker rm -f "${REGISTRY_NAME}" >/dev/null 2>&1 || true
  docker rmi -f \
    "${REGISTRY_ADDR}/sv-agent-api:sha-drill-v1" \
    "${REGISTRY_ADDR}/sv-agent-api:sha-drill-v2" \
    "${REGISTRY_ADDR}/sv-agent-web:sha-drill-v1" \
    "${REGISTRY_ADDR}/sv-agent-web:sha-drill-v2" \
    "${REGISTRY_ADDR}/sv-agent-mcp:sha-drill-v1" \
    "${REGISTRY_ADDR}/sv-agent-mcp:sha-drill-v2" >/dev/null 2>&1 || true
  rm -rf "${WORKDIR}"
}
trap cleanup EXIT

DRILL_START=$(date +%s)

FERNET_KEY="$(uv run --project "${REPO_ROOT}/apps/api" python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')"
cat > "${ENV_FILE}" <<EOF
REM_API_IMAGE=${REGISTRY_ADDR}/sv-agent-api
REM_WEB_IMAGE=${REGISTRY_ADDR}/sv-agent-web
REM_MCP_IMAGE=${REGISTRY_ADDR}/sv-agent-mcp
REM_IMAGE_TAG=sha-drill-v2
REM_POSTGRES_PASSWORD=m35-drill-pg-pass
REM_REDIS_PASSWORD=m35-drill-redis-pass
REM_CREDENTIAL_ENCRYPTION_KEY=${FERNET_KEY}
REM_IDENTITY_HASH_KEY=m35-drill-identity-hash-key
REM_RESOURCE_TICKET_SECRET=m35-drill-ticket-secret
REM_WEB_SESSION_SECRET=m35-drill-web-session-secret
REM_METRICS_SCRAPE_TOKEN=m35-drill-metrics-token
REM_SAGE_DESKTOP_OIDC_ISSUER=https://auth.example.com/oidc
REM_SAGE_DESKTOP_OIDC_JWKS_URI=https://auth.example.com/.well-known/jwks.json
REM_SAGE_DESKTOP_OIDC_AUDIENCE=sv-agent-drill
REM_WEB_BIND_PORT=${WEB_PORT}
REM_MCP_BIND_PORT=${MCP_PORT}
REM_HEALTH_READY_REQUIRE_WORKER=true
REM_HEALTH_READY_REQUIRE_REDIS=true
REM_HEALTH_READY_CACHE_TTL_SECONDS=0.5
EOF

echo "[1/5] Starting ephemeral local registry ${REGISTRY_ADDR}..."
docker rm -f "${REGISTRY_NAME}" >/dev/null 2>&1 || true
docker run -d --name "${REGISTRY_NAME}" -p "127.0.0.1:${REGISTRY_PORT}:5000" registry:2 >/dev/null
for _ in $(seq 1 20); do
  curl -fsS "http://${REGISTRY_ADDR}/v2/" >/dev/null 2>&1 && break
  sleep 0.5
done

echo "[2/5] Building & pushing v1 and v2 SHA images (api, web, mcp-gateway)..."
BUILD_START=$(date +%s)
docker build -f "${REPO_ROOT}/apps/api/Dockerfile" -t "${REGISTRY_ADDR}/sv-agent-api:sha-drill-v1" "${REPO_ROOT}" >/dev/null
docker build -f "${REPO_ROOT}/apps/web/Dockerfile" -t "${REGISTRY_ADDR}/sv-agent-web:sha-drill-v1" "${REPO_ROOT}" >/dev/null
docker build -f "${REPO_ROOT}/infra/mcp-gateway.Dockerfile" -t "${REGISTRY_ADDR}/sv-agent-mcp:sha-drill-v1" "${REPO_ROOT}" >/dev/null
docker tag "${REGISTRY_ADDR}/sv-agent-api:sha-drill-v1" "${REGISTRY_ADDR}/sv-agent-api:sha-drill-v2"
docker tag "${REGISTRY_ADDR}/sv-agent-web:sha-drill-v1" "${REGISTRY_ADDR}/sv-agent-web:sha-drill-v2"
docker tag "${REGISTRY_ADDR}/sv-agent-mcp:sha-drill-v1" "${REGISTRY_ADDR}/sv-agent-mcp:sha-drill-v2"
for img in \
  "${REGISTRY_ADDR}/sv-agent-api:sha-drill-v1" \
  "${REGISTRY_ADDR}/sv-agent-web:sha-drill-v1" \
  "${REGISTRY_ADDR}/sv-agent-mcp:sha-drill-v1" \
  "${REGISTRY_ADDR}/sv-agent-api:sha-drill-v2" \
  "${REGISTRY_ADDR}/sv-agent-web:sha-drill-v2" \
  "${REGISTRY_ADDR}/sv-agent-mcp:sha-drill-v2"; do
  docker push "${img}" >/dev/null
done
BUILD_ELAPSED=$(($(date +%s) - BUILD_START))

echo "[3/5] Removing local tags to prove pull-only deployment..."
docker rmi \
  "${REGISTRY_ADDR}/sv-agent-api:sha-drill-v1" \
  "${REGISTRY_ADDR}/sv-agent-web:sha-drill-v1" \
  "${REGISTRY_ADDR}/sv-agent-mcp:sha-drill-v1" \
  "${REGISTRY_ADDR}/sv-agent-api:sha-drill-v2" \
  "${REGISTRY_ADDR}/sv-agent-web:sha-drill-v2" \
  "${REGISTRY_ADDR}/sv-agent-mcp:sha-drill-v2" >/dev/null

echo "[4/5] Deploying sha-drill-v2 via pull-only docker-compose.prod.yml..."
DEPLOY_START=$(date +%s)
docker compose -p "${PROJECT}" --env-file "${ENV_FILE}" \
  -f "${REPO_ROOT}/infra/docker-compose.prod.yml" --profile local-db \
  pull >/dev/null
docker compose -p "${PROJECT}" --env-file "${ENV_FILE}" \
  -f "${REPO_ROOT}/infra/docker-compose.prod.yml" --profile local-db \
  up -d --no-build >/dev/null
for _ in $(seq 1 60); do
  curl -fsS "http://127.0.0.1:${WEB_PORT}/health/ready" >/dev/null 2>&1 \
    && curl -fsS "http://127.0.0.1:${MCP_PORT}/health/live" >/dev/null 2>&1 \
    && break
  sleep 1
done
curl -fsS "http://127.0.0.1:${WEB_PORT}/health/ready" >/dev/null
curl -fsS "http://127.0.0.1:${MCP_PORT}/health/live" >/dev/null
DEPLOY_ELAPSED=$(($(date +%s) - DEPLOY_START))

echo "[5/5] Rolling back to sha-drill-v1 via rollback_release.sh..."
RB_OUT="$("${REPO_ROOT}/infra/ops/rollback_release.sh" \
  --to-tag sha-drill-v1 \
  --env-file "${ENV_FILE}" \
  --compose-file "${REPO_ROOT}/infra/docker-compose.prod.yml" \
  --project "${PROJECT}" \
  --profile local-db \
  --health-url "http://127.0.0.1:${WEB_PORT}/health/ready" \
  --mcp-health-url "http://127.0.0.1:${MCP_PORT}/health/live" \
  --timeout 60)"

RUNNING_IMG="$(docker inspect "${PROJECT}-api-1" --format '{{.Config.Image}}')"
RUNNING_MCP_IMG="$(docker inspect "${PROJECT}-mcp-gateway-1" --format '{{.Config.Image}}')"
[[ "${RUNNING_IMG}" == "${REGISTRY_ADDR}/sv-agent-api:sha-drill-v1" ]]
[[ "${RUNNING_MCP_IMG}" == "${REGISTRY_ADDR}/sv-agent-mcp:sha-drill-v1" ]]
TOTAL_ELAPSED=$(($(date +%s) - DRILL_START))
echo "REGISTRY_ROLLBACK_DRILL_OK build_push_s=${BUILD_ELAPSED} deploy_v2_s=${DEPLOY_ELAPSED} ${RB_OUT} total_s=${TOTAL_ELAPSED} running_api_image=${RUNNING_IMG} running_mcp_image=${RUNNING_MCP_IMG}"
