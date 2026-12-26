#!/usr/bin/env bash
# Atomic Nginx root-cutover helper with automatic restore on `nginx -t` failure.
# Supports either host Nginx or a running Docker edge container (`--docker-container`).
set -euo pipefail

ACTIVE_CONF=""
TARGET_CONF=""
BACKUP_DIR=""
DOCKER_CONTAINER=""
NGINX_BIN="nginx"
VERIFY_URL=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --active-conf) ACTIVE_CONF="$2"; shift 2 ;;
    --target-conf) TARGET_CONF="$2"; shift 2 ;;
    --backup-dir) BACKUP_DIR="$2"; shift 2 ;;
    --docker-container) DOCKER_CONTAINER="$2"; shift 2 ;;
    --nginx-bin) NGINX_BIN="$2"; shift 2 ;;
    --verify-url) VERIFY_URL="$2"; shift 2 ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done

if [[ -z "${ACTIVE_CONF}" || -z "${TARGET_CONF}" || -z "${BACKUP_DIR}" ]]; then
  echo "Usage: $0 --active-conf <path> --target-conf <path> --backup-dir <dir> [--docker-container <name>] [--verify-url <url>]" >&2
  exit 2
fi

if [[ ! -f "${ACTIVE_CONF}" ]]; then
  echo "ERROR: active conf not found: ${ACTIVE_CONF}" >&2
  exit 1
fi
if [[ ! -f "${TARGET_CONF}" ]]; then
  echo "ERROR: target conf not found: ${TARGET_CONF}" >&2
  exit 1
fi

run_nginx() {
  if [[ -n "${DOCKER_CONTAINER}" ]]; then
    docker exec "${DOCKER_CONTAINER}" nginx "$@"
  else
    "${NGINX_BIN}" "$@"
  fi
}

mkdir -p "${BACKUP_DIR}"
START_TS=$(date +%s)
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
BACKUP_FILE="${BACKUP_DIR}/nginx-pre-cutover-${STAMP}.conf"

cp -f "${ACTIVE_CONF}" "${BACKUP_FILE}"
echo "Backup saved: ${BACKUP_FILE}"

# Overwrite in place so bind-mounted single files keep the same inode inside containers.
cat "${TARGET_CONF}" > "${ACTIVE_CONF}"

if ! run_nginx -t; then
  echo "ERROR: nginx -t failed; restoring backup ${BACKUP_FILE}" >&2
  cat "${BACKUP_FILE}" > "${ACTIVE_CONF}"
  exit 1
fi

run_nginx -s reload

if [[ -n "${VERIFY_URL}" ]]; then
  if command -v curl >/dev/null 2>&1; then
    HTTP_CODE="000"
    for _attempt in $(seq 1 15); do
      HTTP_CODE=$(curl -sS -o /dev/null -w "%{http_code}" --max-time 10 "${VERIFY_URL}" || echo "000")
      if [[ "${HTTP_CODE}" == "200" ]]; then
        break
      fi
      sleep 0.2
    done
    if [[ "${HTTP_CODE}" != "200" ]]; then
      echo "ERROR: verification GET ${VERIFY_URL} returned HTTP ${HTTP_CODE}; restoring backup" >&2
      cat "${BACKUP_FILE}" > "${ACTIVE_CONF}"
      run_nginx -t && run_nginx -s reload
      exit 1
    fi
    echo "Verified ${VERIFY_URL} -> HTTP ${HTTP_CODE}"
  fi
fi

END_TS=$(date +%s)
ELAPSED=$((END_TS - START_TS))
echo "{\"action\":\"cutover\",\"ok\":true,\"backup\":\"${BACKUP_FILE}\",\"elapsed_seconds\":${ELAPSED}}"
