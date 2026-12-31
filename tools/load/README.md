# `tools/load` — Local Load Testing, Protection Checks & Leak Soak

> Zero new Python or npm dependencies: uses the repository's existing `apps/api/.venv` (`httpx`, `asyncio`, `sqlalchemy`, `redis`, `cryptography`, `uvicorn`, `fastapi`) and Docker Compose.
> **Strictly local & synthetic**: attaches backend services to an `internal: true` Docker network with a controllable-latency fake provider (`fake_provider.py`). Never calls paid APIs, never connects to real COS, and never touches production.

## Contents

| File | Purpose |
| --- | --- |
| `fake_provider.py` | Controllable-latency fake OpenAI/TokenHub/VOD/MPS + OIDC issuer + lightweight COS-v5 mock with `/stats` and `/control`. |
| `compose.load.yml` | Overlay layered on `infra/docker-compose.prod.yml` preserving all production `cpus`/`mem_limit`/`pids_limit`/`read_only`/`cap_drop` constraints, binding `127.0.0.1:15xxx`. |
| `d13_ticket.py` | Mints ephemeral HMAC-SHA256 D13 launch tickets for local load-test Web session creation. |
| `metrics_utils.py` | Percentile, RPS, OLS leak-slope, JSON, and CSV helpers. |
| `scenarios.py` | Stepped-concurrency load runner covering all 7 W5-V2 scenarios (login/browse, project create, multi-shot generate, SSE long connections, mixed batch/single, MCP concurrent, project list N+1). |
| `protections.py` | Triggers and verifies quota/fairness, high-cost rate limit, Redis paid-call kill switch, outbox dead letters, and `/health/ready` under load. |
| `soak.py` | Continuous mixed-workload leak-soak runner (`>= 60m`) sampling container memory/CPU, PG connections, open FDs, temp files, and Redis memory. |
| `tests/` | Unit tests for the harness (`pytest tools/load/tests -q`). |

## Prerequisites

1. Sync backend virtualenv (Python 3.12):
   ```bash
   env -u HTTPS_PROXY -u HTTP_PROXY -u ALL_PROXY uv sync --project apps/api --python 3.12 --all-extras --frozen
   ```
2. Build local images tagged with `v2-*`:
   ```bash
   env -u HTTPS_PROXY -u HTTP_PROXY -u ALL_PROXY docker build -f apps/api/Dockerfile -t v2-api:local .
   env -u HTTPS_PROXY -u HTTP_PROXY -u ALL_PROXY docker build -f apps/web/Dockerfile -t v2-web:local .
   env -u HTTPS_PROXY -u HTTP_PROXY -u ALL_PROXY docker build -f infra/mcp-gateway.Dockerfile -t v2-mcp:local .
   ```
3. Generate an ephemeral `.env` file outside the repo (never commit secrets):
   ```bash
   ENV_FILE="$(mktemp -t v2-load-env.XXXXXX)"
   chmod 600 "$ENV_FILE"
   # Populate REM_POSTGRES_PASSWORD, REM_REDIS_PASSWORD, REM_CREDENTIAL_ENCRYPTION_KEY,
   # REM_IDENTITY_HASH_KEY, REM_RESOURCE_TICKET_SECRET, REM_METRICS_SCRAPE_TOKEN,
   # REM_WEB_SESSION_SECRET, REM_WEB_TICKET_SECRET, REM_MCP_DOWNLOAD_SECRET,
   # REM_API_IMAGE=v2-api, REM_WEB_IMAGE=v2-web, REM_MCP_IMAGE=v2-mcp, REM_IMAGE_TAG=local
   ```

## Running

Start the isolated stack (always strip proxy vars):

```bash
env -u HTTPS_PROXY -u HTTP_PROXY -u ALL_PROXY \
  docker compose -p v2-load --env-file "$ENV_FILE" \
  -f infra/docker-compose.prod.yml \
  -f tools/load/compose.load.yml --profile local-db up -d
```

Run scenarios, protection checks, or soak test:

```bash
# Unit tests (no Docker required)
env -u HTTPS_PROXY -u HTTP_PROXY -u ALL_PROXY uv run --project apps/api python -m pytest tools/load/tests -q

# All 7 stepped-concurrency scenarios
env -u HTTPS_PROXY -u HTTP_PROXY -u ALL_PROXY uv run --project apps/api python -m tools.load.scenarios \
  --env-file "$ENV_FILE" --output-dir /tmp/v2-load-out/scenarios

# Protection mechanism checks
env -u HTTPS_PROXY -u HTTP_PROXY -u ALL_PROXY uv run --project apps/api python -m tools.load.protections \
  --env-file "$ENV_FILE" --output-dir /tmp/v2-load-out/protections

# 61-minute leak soak
env -u HTTPS_PROXY -u HTTP_PROXY -u ALL_PROXY uv run --project apps/api python -m tools.load.soak \
  --env-file "$ENV_FILE" --duration-seconds 3660 --sample-interval 30 \
  --output-dir /tmp/v2-load-out/soak
```

## Cleanup

```bash
env -u HTTPS_PROXY -u HTTP_PROXY -u ALL_PROXY \
  docker compose -p v2-load --env-file "$ENV_FILE" \
  -f infra/docker-compose.prod.yml \
  -f tools/load/compose.load.yml --profile local-db down -v --remove-orphans
rm -f "$ENV_FILE"
```
