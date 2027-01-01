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

usage() {
  cat <<'EOF'
Usage: rollback_release.sh --to-tag <sha-tag> [options]

Options:
  --to-tag <tag>           Target immutable image tag (required)
  --env-file <path>        Path to compose .env file (default: .env)
  --compose-file <path>    Compose file path (default: infra/docker-compose.prod.yml)
  --project <name>         Compose project name (default: sv-agent-prod)
  --profile <name>         Additional compose profile (repeatable)
  --health-url <url>       API readiness URL (default: http://127.0.0.1:8080/health/ready)
  --mcp-health-url <url>   Override MCP gateway liveness URL. When compose includes
                           mcp-gateway and this flag is omitted, defaults to
                           http://127.0.0.1:${REM_MCP_BIND_PORT:-8081}/health/live
                           (reading REM_MCP_BIND_PORT from --env-file, fallback 8081).
  --timeout <seconds>      Health check timeout in seconds (default: 60)
  -h, --help               Show this help message and exit
EOF
}

read_env_var() {
  local file="$1"
  local key="$2"
  local line=""
  local val=""
  local result=""
  while IFS= read -r line || [[ -n "${line}" ]]; do
    line="${line%$'\r'}"
    # Skip blank lines and comments.
    if [[ "${line}" =~ ^[[:space:]]*(#|$) ]]; then
      continue
    fi
    if [[ "${line}" =~ ^[[:space:]]*(export[[:space:]]+)?${key}=(.*)$ ]]; then
      val="${BASH_REMATCH[2]}"
      # Trim leading and trailing whitespace around unquoted value.
      val="${val#"${val%%[![:space:]]*}"}"
      val="${val%"${val##*[![:space:]]}"}"
      if [[ "${#val}" -ge 2 && "${val:0:1}" == '"' && "${val: -1}" == '"' ]]; then
        val="${val:1:${#val}-2}"
      elif [[ "${#val}" -ge 2 && "${val:0:1}" == "'" && "${val: -1}" == "'" ]]; then
        val="${val:1:${#val}-2}"
      fi
      result="${val}"
    fi
  done < "${file}"
  printf '%s' "${result}"
}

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
    -h|--help) usage; exit 0 ;;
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
  -f "${COMPOSE_FILE}" ${EXTRA_PROFILES[@]+"${EXTRA_PROFILES[@]}"} \
  config --services 2>/dev/null | grep -qx 'mcp-gateway'; then
  SERVICES+=(mcp-gateway)
  HAS_MCP=1
fi

if [[ ${HAS_MCP} -eq 1 && -z "${MCP_HEALTH_URL}" ]]; then
  MCP_BIND_PORT="$(read_env_var "${ENV_FILE}" "REM_MCP_BIND_PORT")"
  MCP_BIND_PORT="${MCP_BIND_PORT:-8081}"
  MCP_HEALTH_URL="http://127.0.0.1:${MCP_BIND_PORT}/health/live"
fi

# Verify target images exist in registry before switching live services.
docker compose -p "${COMPOSE_PROJECT}" --env-file "${TMP_ENV}" \
  -f "${COMPOSE_FILE}" ${EXTRA_PROFILES[@]+"${EXTRA_PROFILES[@]}"} \
  pull "${SERVICES[@]}"

mv "${TMP_ENV}" "${ENV_FILE}"

docker compose -p "${COMPOSE_PROJECT}" --env-file "${ENV_FILE}" \
  -f "${COMPOSE_FILE}" ${EXTRA_PROFILES[@]+"${EXTRA_PROFILES[@]}"} \
  up -d --no-build --no-deps "${SERVICES[@]}"

DEADLINE=$((START_TS + TIMEOUT_SECONDS))
while true; do
  API_OK=0
  MCP_OK=1
  if curl -fsS --max-time 3 "${HEALTH_URL}" >/dev/null 2>&1; then
    API_OK=1
  fi
  if [[ ${HAS_MCP} -eq 1 ]]; then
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
    echo "ERROR: health check(s) did not recover within ${TIMEOUT_SECONDS}s after rollback to ${TO_TAG} (api_ok=${API_OK} mcp_ok=${MCP_OK} mcp_health_url=${MCP_HEALTH_URL:-none})" >&2
    exit 1
  fi
  sleep 1
done
