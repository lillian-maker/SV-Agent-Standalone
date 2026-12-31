#!/usr/bin/env bash
# One-click image-version rollback for pull-only production compose (M3-5 / DEC-M3-04).
# Provenance note: 新写实现，非从生产服务器迁入。
# Never runs `alembic downgrade`: database migrations remain expand-only / forward-only.
set -euo pipefail

TO_TAG=""
ENV_FILE=".env"
COMPOSE_FILE="infra/docker-compose.prod.yml"
COMPOSE_PROJECT="sv-agent-prod"
EXTRA_PROFILES=()
HEALTH_URL="http://127.0.0.1:8080/health/ready"
MCP_HEALTH_URL=""
TIMEOUT_SECONDS=60

while [[ $# -gt 0 ]]; do
  case "$1" in
    --to-tag) TO_TAG="$2"; shift 2 ;;
    --env-file) ENV_FILE="$2"; shift 2 ;;
    --compose-file) COMPOSE_FILE="$2"; shift 2 ;;
    --project) COMPOSE_PROJECT="$2"; shift 2 ;;
    --profile) EXTRA_PROFILES+=(--profile "$2"); shift 2 ;;
    --health-url) HEALTH_URL="$2"; shift 2 ;;
    --mcp-health-url) MCP_HEALTH_URL="$2"; shift 2 ;;
    --timeout) TIMEOUT_SECONDS="$2"; shift 2 ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done

if [[ -z "${TO_TAG}" ]]; then
  echo "ERROR: --to-tag <sha-tag> is required" >&2
  exit 2
fi
if [[ ! -f "${ENV_FILE}" ]]; then
  echo "ERROR: env file not found: ${ENV_FILE}" >&2
  exit 2
fi

START_TS=$(date +%s)
TMP_ENV="$(mktemp)"
trap 'rm -f "${TMP_ENV}"' EXIT

if grep -q '^REM_IMAGE_TAG=' "${ENV_FILE}"; then
  sed "s|^REM_IMAGE_TAG=.*|REM_IMAGE_TAG=${TO_TAG}|" "${ENV_FILE}" > "${TMP_ENV}"
else
  cp "${ENV_FILE}" "${TMP_ENV}"
  printf '\nREM_IMAGE_TAG=%s\n' "${TO_TAG}" >> "${TMP_ENV}"
fi

SERVICES=(api worker reconciler web)
HAS_MCP=0
if docker compose -p "${COMPOSE_PROJECT}" --env-file "${TMP_ENV}" \
  -f "${COMPOSE_FILE}" "${EXTRA_PROFILES[@]}" \
  config --services 2>/dev/null | grep -qx 'mcp-gateway'; then
  SERVICES+=(mcp-gateway)
  HAS_MCP=1
fi

# Verify target images exist in registry before switching live services.
docker compose -p "${COMPOSE_PROJECT}" --env-file "${TMP_ENV}" \
  -f "${COMPOSE_FILE}" "${EXTRA_PROFILES[@]}" \
  pull "${SERVICES[@]}"

mv "${TMP_ENV}" "${ENV_FILE}"

docker compose -p "${COMPOSE_PROJECT}" --env-file "${ENV_FILE}" \
  -f "${COMPOSE_FILE}" "${EXTRA_PROFILES[@]}" \
  up -d --no-build --no-deps "${SERVICES[@]}"

DEADLINE=$((START_TS + TIMEOUT_SECONDS))
while true; do
  API_OK=0
  MCP_OK=1
  if curl -fsS --max-time 3 "${HEALTH_URL}" >/dev/null 2>&1; then
    API_OK=1
  fi
  if [[ ${HAS_MCP} -eq 1 && -n "${MCP_HEALTH_URL}" ]]; then
    if curl -fsS --max-time 3 "${MCP_HEALTH_URL}" >/dev/null 2>&1; then
      MCP_OK=1
    else
      MCP_OK=0
    fi
  fi
  if [[ ${API_OK} -eq 1 && ${MCP_OK} -eq 1 ]]; then
    ELAPSED=$(($(date +%s) - START_TS))
    echo "ROLLBACK_OK tag=${TO_TAG} services=${SERVICES[*]} elapsed_seconds=${ELAPSED}"
    exit 0
  fi
  if [[ $(date +%s) -ge ${DEADLINE} ]]; then
    echo "ERROR: health check(s) did not recover within ${TIMEOUT_SECONDS}s after rollback to ${TO_TAG} (api_ok=${API_OK} mcp_ok=${MCP_OK})" >&2
    exit 1
  fi
  sleep 1
done
