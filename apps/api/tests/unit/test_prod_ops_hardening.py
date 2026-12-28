"""TDD red-phase tests for M3-5 production compose, Dockerfile, Nginx, and ops assets."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[4]
PROD_COMPOSE = REPO_ROOT / "infra" / "docker-compose.prod.yml"
API_DOCKERFILE = REPO_ROOT / "apps" / "api" / "Dockerfile"
REVERSE_PROXY_CONF = REPO_ROOT / "infra" / "reverse-proxy.example.conf"
CONSOLE_LOC_CONF = REPO_ROOT / "infra" / "nginx-console-location.conf"


def _run_compose_config(env_overrides: dict[str, str]) -> subprocess.CompletedProcess[str]:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", ""),
        **env_overrides,
    }
    return subprocess.run(
        ["docker", "compose", "-f", str(PROD_COMPOSE), "--profile", "local-db", "config", "-q"],
        cwd=REPO_ROOT,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )


def _extract_location_block(text: str, location_header: str) -> str:
    pattern = re.compile(rf"location\s+{re.escape(location_header)}\s*\{{")
    match = pattern.search(text)
    assert match is not None, f"Missing location block: {location_header}"
    depth = 1
    idx = match.end()
    start = idx
    while idx < len(text) and depth > 0:
        if text[idx] == "{":
            depth += 1
        elif text[idx] == "}":
            depth -= 1
        idx += 1
    return text[start : idx - 1]


def test_prod_compose_all_services_define_cpu_and_memory_limits() -> None:
    compose = yaml.safe_load(PROD_COMPOSE.read_text(encoding="utf-8"))
    services = compose["services"]
    assert services, "Expected services in docker-compose.prod.yml"

    for name, cfg in services.items():
        assert cfg.get("cpus") is not None, f"service {name} missing cpus limit"
        assert cfg.get("mem_limit") is not None, f"service {name} missing mem_limit"
        security_opt = cfg.get("security_opt") or []
        assert "no-new-privileges:true" in security_opt, (
            f"service {name} missing no-new-privileges:true"
        )


def test_prod_compose_redis_enforces_aof_maxmemory_noeviction_and_password() -> None:
    compose = yaml.safe_load(PROD_COMPOSE.read_text(encoding="utf-8"))
    redis_cfg = compose["services"]["redis"]
    cmd = redis_cfg.get("command") or ""
    cmd_text = " ".join(cmd) if isinstance(cmd, list) else str(cmd)

    assert "--appendonly yes" in cmd_text
    assert "--maxmemory" in cmd_text
    assert "--maxmemory-policy noeviction" in cmd_text
    assert "--requirepass" in cmd_text

    volumes = redis_cfg.get("volumes") or []
    assert any("redis-data:/data" in str(v) for v in volumes), (
        "redis service must mount redis-data:/data for AOF persistence"
    )

    base_env = {
        "REM_CREDENTIAL_ENCRYPTION_KEY": "MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=",
        "REM_IDENTITY_HASH_KEY": "prod-identity-hash-key-placeholder",
        "REM_RESOURCE_TICKET_SECRET": "prod-resource-ticket-secret-placeholder",
        "REM_POSTGRES_PASSWORD": "prod-postgres-password-placeholder",
        "REM_METRICS_SCRAPE_TOKEN": "prod-metrics-token-placeholder",
    }
    res_missing = _run_compose_config(base_env)
    assert res_missing.returncode != 0, "Expected config failure when REM_REDIS_PASSWORD missing"

    res_empty = _run_compose_config({**base_env, "REM_REDIS_PASSWORD": ""})
    assert res_empty.returncode != 0, "Expected config failure when REM_REDIS_PASSWORD empty"


def test_api_dockerfile_pins_ffmpeg_base_image_by_digest() -> None:
    dockerfile = API_DOCKERFILE.read_text(encoding="utf-8")
    assert re.search(
        r"^FROM\s+mwader/static-ffmpeg:7\.1@sha256:[0-9a-f]{64}\s+AS\s+ffmpeg\s*$",
        dockerfile,
        flags=re.MULTILINE,
    ), "apps/api/Dockerfile must pin mwader/static-ffmpeg:7.1 by SHA-256 digest"


def test_nginx_configs_define_api_limit_zone_and_remove_static_250m() -> None:
    reverse_proxy = REVERSE_PROXY_CONF.read_text(encoding="utf-8")
    assert re.search(
        r"limit_req_zone\s+\$binary_remote_addr\s+zone=api_limit:",
        reverse_proxy,
    ), "reverse-proxy.example.conf must define limit_req_zone for zone=api_limit"

    console_conf = CONSOLE_LOC_CONF.read_text(encoding="utf-8")
    static_block = _extract_location_block(console_conf, "/console/")
    assert "client_max_body_size 250m" not in static_block, (
        "Static location /console/ must not set client_max_body_size 250m"
    )


def test_alert_rules_and_ops_scripts_exist_in_repo() -> None:
    required_paths = [
        "infra/observability/alerts.yml",
        "infra/ops/backup_databases_to_cos.py",
        "infra/ops/reconcile_storage.py",
        "infra/ops/rollback_release.sh",
        "infra/ops/drill_backup_restore.sh",
        "docs/operations/slo-oncall-runbook.md",
    ]
    missing = [rel for rel in required_paths if not (REPO_ROOT / rel).is_file()]
    assert missing == [], f"Missing required M3-5 ops/observability files: {missing}"


def test_prod_compose_reconciler_mounts_outputs_data_for_purge() -> None:
    compose = yaml.safe_load(PROD_COMPOSE.read_text(encoding="utf-8"))
    rec_cfg = compose["services"]["reconciler"]
    volumes = rec_cfg.get("volumes") or []
    assert any("outputs-data:/workspace/outputs" in str(v) for v in volumes), (
        "reconciler must mount outputs-data:/workspace/outputs to purge expired reference videos"
    )
    assert rec_cfg.get("read_only") is True
