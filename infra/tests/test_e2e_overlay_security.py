from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]

REPO_ROOT = Path(__file__).parents[2]
PROD_COMPOSE = REPO_ROOT / "infra" / "docker-compose.prod.yml"
E2E_OVERLAY = REPO_ROOT / "infra" / "docker-compose.e2e-overlay.yml"

FORBIDDEN_HARDENING_OVERRIDE_KEYS = frozenset(
    {
        "read_only",
        "cap_drop",
        "cap_add",
        "security_opt",
        "privileged",
        "user",
        "cpus",
        "mem_limit",
        "mem_reservation",
        "pids_limit",
        "tmpfs",
        "volumes",
        "network_mode",
        "pid",
        "ipc",
    }
)

ALLOWED_TOP_LEVEL_KEYS = frozenset({"services"})
ALLOWED_SERVICES = frozenset(
    {"dev-oidc", "migrate", "api", "worker", "reconciler", "web", "mcp-gateway"}
)
ALLOWED_SERVICE_KEYS: dict[str, frozenset[str]] = {
    "dev-oidc": frozenset({"build", "image", "command", "environment", "ports", "healthcheck"}),
    "migrate": frozenset({"command", "environment"}),
    "api": frozenset({"environment", "depends_on"}),
    "worker": frozenset({"environment"}),
    "reconciler": frozenset({"environment"}),
    "web": frozenset({"environment", "ports"}),
    "mcp-gateway": frozenset({"environment", "ports"}),
}
ALLOWED_ENV_KEYS: dict[str, frozenset[str]] = {
    "dev-oidc": frozenset({"DEV_OIDC_ISSUER", "DEV_OIDC_AUDIENCE", "DEV_OIDC_PORT"}),
    "migrate": frozenset(
        {
            "REM_ENVIRONMENT",
            "REM_ACCESS_TOKEN_TENANT_ID",
            "REM_SAGE_DESKTOP_OIDC_ISSUER",
            "REM_IDENTITY_HASH_KEY",
            "REM_STORE_WORKFLOW_LIVE_CHARGE_ENABLED",
        }
    ),
    "api": frozenset(
        {
            "REM_ENVIRONMENT",
            "REM_ALLOW_PRIVATE_PROVIDER_BASE_URLS",
            "REM_SAGE_DESKTOP_JWKS_ALLOW_PRIVATE_URLS",
            "REM_SAGE_DESKTOP_OIDC_ISSUER",
            "REM_SAGE_DESKTOP_OIDC_JWKS_URI",
            "REM_SAGE_DESKTOP_OIDC_AUDIENCE",
            "REM_STORE_WORKFLOW_LIVE_CHARGE_ENABLED",
            "REM_STUDIO_HIGH_COST_RATE_LIMIT_PER_MINUTE",
        }
    ),
    "worker": frozenset(
        {
            "REM_ENVIRONMENT",
            "REM_ALLOW_PRIVATE_PROVIDER_BASE_URLS",
            "REM_SAGE_DESKTOP_JWKS_ALLOW_PRIVATE_URLS",
            "REM_SAGE_DESKTOP_OIDC_ISSUER",
            "REM_SAGE_DESKTOP_OIDC_JWKS_URI",
            "REM_SAGE_DESKTOP_OIDC_AUDIENCE",
            "REM_STORE_WORKFLOW_LIVE_CHARGE_ENABLED",
        }
    ),
    "reconciler": frozenset(
        {
            "REM_ENVIRONMENT",
            "REM_STORE_WORKFLOW_LIVE_CHARGE_ENABLED",
        }
    ),
    "web": frozenset(
        {
            "REM_WEB_FRAME_ANCESTORS",
            "REM_WEB_TRUSTED_PROXY_CIDRS",
            "REM_WEB_TRUSTED_PROTO_CIDRS",
            "REM_WEB_OPS_ALLOWED_CIDRS",
        }
    ),
    "mcp-gateway": frozenset({"REM_MCP_ALLOWED_ORIGINS", "REM_MCP_TRUSTED_PROTO_CIDRS"}),
}


def _load_yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def test_e2e_overlay_contains_only_allowlisted_keys_and_never_relaxes_hardening() -> None:
    overlay = _load_yaml(E2E_OVERLAY)
    assert set(overlay.keys()) <= ALLOWED_TOP_LEVEL_KEYS

    services = overlay.get("services")
    assert isinstance(services, dict)
    assert set(services.keys()) <= ALLOWED_SERVICES

    for name, cfg in services.items():
        assert isinstance(cfg, dict), f"service {name} must be a mapping"
        keys = set(cfg.keys())
        forbidden_hits = keys & FORBIDDEN_HARDENING_OVERRIDE_KEYS
        assert not forbidden_hits, f"service {name} overrides forbidden hardening key(s): {sorted(forbidden_hits)}"
        extra = keys - ALLOWED_SERVICE_KEYS[name]
        assert not extra, f"service {name} contains non-allowlisted key(s): {sorted(extra)}"

        env = cfg.get("environment") or {}
        assert isinstance(env, dict)
        extra_env = set(env.keys()) - ALLOWED_ENV_KEYS[name]
        assert not extra_env, f"service {name} contains non-allowlisted env key(s): {sorted(extra_env)}"

        if name in {"migrate", "api", "worker", "reconciler"}:
            assert env.get("REM_ENVIRONMENT") == "staging", f"{name} must set REM_ENVIRONMENT=staging"
            assert (
                str(env.get("REM_STORE_WORKFLOW_LIVE_CHARGE_ENABLED")).lower() == "false"
            ), f"{name} must lock REM_STORE_WORKFLOW_LIVE_CHARGE_ENABLED=false"

        ports = cfg.get("ports") or []
        for entry in ports:
            assert isinstance(entry, str) and entry.startswith("127.0.0.1:"), (
                f"service {name} exposes non-loopback port: {entry!r}"
            )


def test_prod_compose_keeps_hardening_baseline_intact_under_overlay() -> None:
    prod = _load_yaml(PROD_COMPOSE)
    overlay = _load_yaml(E2E_OVERLAY)
    prod_services = prod["services"]
    overlay_services = overlay["services"]

    for hardened in ("redis", "migrate", "api", "worker", "reconciler"):
        base = prod_services[hardened]
        ov = overlay_services.get(hardened, {})
        assert base.get("read_only") is True, f"{hardened} must remain read_only in prod compose"
        assert "ALL" in (base.get("cap_drop") or []), f"{hardened} must drop ALL caps"
        assert "no-new-privileges:true" in (base.get("security_opt") or [])
        assert base.get("mem_limit")
        assert base.get("cpus")
        assert base.get("pids_limit")
        assert not (set(ov.keys()) & FORBIDDEN_HARDENING_OVERRIDE_KEYS)

    # Production compose must retain the default 20/min high-cost rate limit.
    assert (
        prod_services["api"]["environment"].get("REM_STUDIO_HIGH_COST_RATE_LIMIT_PER_MINUTE")
        == "${REM_STUDIO_HIGH_COST_RATE_LIMIT_PER_MINUTE:-20}"
    )
