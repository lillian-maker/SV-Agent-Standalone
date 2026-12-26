#!/usr/bin/env bash
# Fast (< 2 min) rollback for root-path Nginx cutover.
# Restores a saved pre-cutover config, validates with `nginx -t`, reloads, and reports elapsed seconds.
set -euo pipefail

ACTIVE_CONF=""
BACKUP_CONF=""
BACKUP_DIR=""
DOCKER_CONTAINER=""
NGINX_BIN="nginx"
VERIFY_URL=""
VERIFY_EXPECT=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --active-conf) ACTIVE_CONF="$2"; shift 2 ;;
    --backup-conf) BACKUP_CONF="$2"; shift 2 ;;
    --backup-dir) BACKUP_DIR="$2"; shift 2 ;;
    --docker-container) DOCKER_CONTAINER="$2"; shift 2 ;;
    --nginx-bin) NGINX_BIN="$2"; shift 2 ;;
    --verify-url) VERIFY_URL="$2"; shift 2 ;;
    --verify-expect) VERIFY_EXPECT="$2"; shift 2 ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done

if [[ -z "${ACTIVE_CONF}" ]]; then
  echo "Usage: $0 --active-conf <path> (--backup-conf <path> | --backup-dir <dir>) [--docker-container <name>] [--verify-url <url>] [--verify-expect <substring>]" >&2
  exit 2
fi

if [[ -z "${BACKUP_CONF}" ]]; then
  if [[ -z "${BACKUP_DIR}" || ! -d "${BACKUP_DIR}" ]]; then
    echo "ERROR: provide --backup-conf or a valid --backup-dir" >&2
    exit 1
  fi
  BACKUP_CONF=$(ls -1t "${BACKUP_DIR}"/nginx-pre-cutover-*.conf 2>/dev/null | head -n 1 || true)
fi

if [[ -z "${BACKUP_CONF}" || ! -f "${BACKUP_CONF}" ]]; then
  echo "ERROR: backup conf not found: ${BACKUP_CONF}" >&2
  exit 1
fi

run_nginx() {
  if [[ -n "${DOCKER_CONTAINER}" ]]; then
    docker exec "${DOCKER_CONTAINER}" nginx "$@"
  else
    "${NGINX_BIN}" "$@"
  fi
}

START_TS=$(date +%s)
# Overwrite in place so bind-mounted single files keep their inode inside containers.
cat "${BACKUP_CONF}" > "${ACTIVE_CONF}"
run_nginx -t
run_nginx -s reload

if [[ -n "${VERIFY_URL}" ]]; then
  if command -v curl >/dev/null 2>&1; then
    VERIFIED=0
    LAST_CODE="000"
    for _attempt in $(seq 1 15); do
      BODY=$(curl -sS --max-time 10 -w "\n%{http_code}" "${VERIFY_URL}" || printf "\n000")
      LAST_CODE=$(printf "%s" "${BODY}" | tail -n 1)
      if [[ "${LAST_CODE}" == "200" ]]; then
        if [[ -z "${VERIFY_EXPECT}" ]] || printf "%s" "${BODY}" | grep -q "${VERIFY_EXPECT}"; then
          VERIFIED=1
          break
        fi
      fi
      sleep 0.2
    done
    if [[ "${VERIFIED}" != "1" ]]; then
      echo "ERROR: rollback verification GET ${VERIFY_URL} failed (last HTTP ${LAST_CODE})" >&2
      exit 1
    fi
  fi
fi

END_TS=$(date +%s)
ELAPSED=$((END_TS - START_TS))
echo "{\"action\":\"rollback\",\"ok\":true,\"restored_from\":\"${BACKUP_CONF}\",\"elapsed_seconds\":${ELAPSED}}"
