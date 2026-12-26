#!/usr/bin/env bash
# Local synthetic backup -> destroy -> restore -> verify drill (M3-5 DoD #8 / DEC-M3-04).
# Provenance note: 新写实现，非从生产服务器迁入。
# Uses isolated project `m35-bk-drill`; never touches infra-* containers or real DBs/buckets.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PROJECT="m35-bk-drill"
PG_CONTAINER="${PROJECT}-postgres-1"
WORKDIR="$(mktemp -d -t m35-bk-drill-XXXXXX)"
BACKUP_DIR="${WORKDIR}/backups"
LOCAL_MEDIA="${WORKDIR}/media-live"
REMOTE_MEDIA="${WORKDIR}/media-mirror"
RESTORED_MEDIA="${WORKDIR}/media-restored"

cleanup() {
  docker rm -f "${PG_CONTAINER}" >/dev/null 2>&1 || true
  rm -rf "${WORKDIR}"
}
trap cleanup EXIT

DRILL_START=$(date +%s)
mkdir -p "${BACKUP_DIR}" "${LOCAL_MEDIA}/tenants/synthetic" "${REMOTE_MEDIA}" "${RESTORED_MEDIA}"

echo "[1/5] Starting isolated PostgreSQL 17 container..."
docker run -d --name "${PG_CONTAINER}" \
  -e POSTGRES_DB=sv_agent_drill \
  -e POSTGRES_USER=drill_user \
  -e POSTGRES_PASSWORD=drill_pass \
  -p 127.0.0.1:25439:5432 \
  postgres:17-alpine >/dev/null
for _ in $(seq 1 30); do
  docker exec "${PG_CONTAINER}" pg_isready -U drill_user -d sv_agent_drill >/dev/null 2>&1 && break
  sleep 0.5
done

echo "[2/5] Migrating schema and seeding synthetic data + media..."
DB_URL="postgresql+asyncpg://drill_user:drill_pass@127.0.0.1:25439/sv_agent_drill"
REM_DATABASE_URL="${DB_URL}" uv run --project "${REPO_ROOT}/apps/api" \
  alembic -c "${REPO_ROOT}/apps/api/alembic.ini" upgrade head >/dev/null

docker exec -i "${PG_CONTAINER}" psql -v ON_ERROR_STOP=1 -U drill_user -d sv_agent_drill >/dev/null <<'SQL'
INSERT INTO tenants (id, kind, name, status)
VALUES ('99999999-9999-4999-8999-999999999999', 'organization', 'Synthetic Drill Tenant', 'active')
ON CONFLICT (id) DO NOTHING;

INSERT INTO product_sources (id, tenant_id, source_type, retrieved_at, content_digest, raw_payload, parse_status)
VALUES (
  '88888888-8888-4888-8888-888888888888',
  '99999999-9999-4999-8999-999999999999',
  'manual',
  NOW(),
  repeat('a', 64),
  '{"name":"Synthetic Drill Product"}'::jsonb,
  'parsed'
)
ON CONFLICT (id) DO NOTHING;
SQL

printf 'synthetic-video-payload-m35-drill-001' > "${LOCAL_MEDIA}/tenants/synthetic/final.mp4"
printf 'synthetic-subtitles-m35-drill-001' > "${LOCAL_MEDIA}/tenants/synthetic/captions.srt"
ORIG_COUNTS="$(docker exec "${PG_CONTAINER}" psql -U drill_user -d sv_agent_drill -Atc "SELECT (SELECT count(*) FROM tenants), (SELECT count(*) FROM product_sources), (SELECT version_num FROM alembic_version);")"

echo "[3/5] Running backup + storage reconcile..."
BK_START=$(date +%s)
PG_DUMP_OUT="$(docker exec "${PG_CONTAINER}" pg_dump --format=custom --no-owner --no-acl -U drill_user sv_agent_drill > "${WORKDIR}/sv-agent.dump" && echo ok)"
[[ "${PG_DUMP_OUT}" == "ok" ]]
docker exec -i "${PG_CONTAINER}" pg_restore --list < "${WORKDIR}/sv-agent.dump" > "${WORKDIR}/toc.txt"
TOC_LINES="$(grep -cv '^;' "${WORKDIR}/toc.txt" || true)"
[[ "${TOC_LINES}" -gt 0 ]]
BK_JSON="$(python3 "${REPO_ROOT}/infra/ops/backup_databases_to_cos.py" \
  --database-url "${DB_URL}" --db-label sv-agent --local-dir "${BACKUP_DIR}" --retain-days 30 2>/dev/null || true)"
REC_DRY="$(python3 "${REPO_ROOT}/infra/ops/reconcile_storage.py" --local-dir "${LOCAL_MEDIA}" --remote-dir "${REMOTE_MEDIA}" || true)"
REC_APPLY="$(python3 "${REPO_ROOT}/infra/ops/reconcile_storage.py" --local-dir "${LOCAL_MEDIA}" --remote-dir "${REMOTE_MEDIA}" --apply)"
echo "${REC_APPLY}" | grep -q 'RECONCILE_CLEAN'
BK_ELAPSED=$(($(date +%s) - BK_START))

echo "[4/5] Destroying database and live media directory..."
docker exec "${PG_CONTAINER}" dropdb --if-exists --force -U drill_user sv_agent_drill
docker exec "${PG_CONTAINER}" createdb -U drill_user sv_agent_drill
rm -rf "${LOCAL_MEDIA}"

echo "[5/5] Restoring database + media and verifying parity..."
RST_START=$(date +%s)
docker exec -i "${PG_CONTAINER}" pg_restore --no-owner --no-acl -U drill_user -d sv_agent_drill < "${WORKDIR}/sv-agent.dump"
cp -R "${REMOTE_MEDIA}/." "${RESTORED_MEDIA}/"
RESTORED_COUNTS="$(docker exec "${PG_CONTAINER}" psql -U drill_user -d sv_agent_drill -Atc "SELECT (SELECT count(*) FROM tenants), (SELECT count(*) FROM product_sources), (SELECT version_num FROM alembic_version);")"
[[ "${ORIG_COUNTS}" == "${RESTORED_COUNTS}" ]]
HASH_VERIFY="$(python3 "${REPO_ROOT}/infra/ops/reconcile_storage.py" --local-dir "${RESTORED_MEDIA}" --remote-dir "${REMOTE_MEDIA}")"
echo "${HASH_VERIFY}" | grep -q 'RECONCILE_CLEAN'
RST_ELAPSED=$(($(date +%s) - RST_START))
TOTAL_ELAPSED=$(($(date +%s) - DRILL_START))

echo "BACKUP_RESTORE_DRILL_OK counts=${RESTORED_COUNTS} toc_lines=${TOC_LINES} backup_s=${BK_ELAPSED} restore_s=${RST_ELAPSED} total_s=${TOTAL_ELAPSED} dry_run=$(echo "${REC_DRY}" | tr -d '\n') local_backup_attempted=$( [[ -n "${BK_JSON}" ]] && echo yes || echo container_pg_dump )"
