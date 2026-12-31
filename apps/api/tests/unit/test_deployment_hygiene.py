import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).parents[4]
PROD_COMPOSE = REPO_ROOT / "infra" / "docker-compose.prod.yml"
ENV_EXAMPLE = REPO_ROOT / ".env.example"
OPS_DOCS_DIR = REPO_ROOT / "docs" / "operations"
WEB_DOCKERFILE = REPO_ROOT / "apps" / "web" / "Dockerfile"
WEB_NGINX_CONF = REPO_ROOT / "apps" / "web" / "nginx.conf"

TUNING_VARS = {
    "REM_VIDEO_PROJECT_ASSET_MAX_BYTES",
    "REM_PROVIDER_TEST_TIMEOUT_SECONDS",
    "REM_OUTBOX_MAX_DELIVERY_ATTEMPTS",
    "REM_OUTBOX_MAX_DELIVERY_AGE_SECONDS",
    "REM_OUTBOX_RETRY_BASE_SECONDS",
    "REM_OUTBOX_RETRY_MAX_SECONDS",
    "REM_QUOTA_TIMEZONE",
    "REM_QUOTA_DEFAULT_DAILY_CREDITS",
    "REM_QUOTA_DEFAULT_MONTHLY_CREDITS",
    "REM_QUOTA_DEFAULT_SINGLE_RUN_CREDITS",
    "REM_QUOTA_DEFAULT_BATCH_CREDITS",
    "REM_QUOTA_DEFAULT_MAX_VARIANTS_PER_BATCH",
    "REM_QUOTA_DEFAULT_MAX_CONCURRENT_PROJECTS",
    "REM_QUOTA_DEFAULT_MAX_CONCURRENT_SHOTS",
    "REM_SCHEDULER_MAX_BATCH_IN_FLIGHT_PER_TENANT",
    "REM_STUDIO_FEATURE_BATCH_VARIANTS",
    "REM_STUDIO_FEATURE_MULTI_ASPECT_RATIO",
    "REM_SHARED_ARTIFACT_WAIT_TIMEOUT_SECONDS",
}

FULL_PROD_ENV = {
    "REM_CREDENTIAL_ENCRYPTION_KEY": "MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=",
    "REM_IDENTITY_HASH_KEY": "prod-identity-hash-key-placeholder",
    "REM_RESOURCE_TICKET_SECRET": "prod-resource-ticket-secret-placeholder",
    "REM_POSTGRES_PASSWORD": "prod-postgres-password-placeholder",
    "REM_REDIS_PASSWORD": "prod-redis-password-placeholder",
    "REM_METRICS_SCRAPE_TOKEN": "prod-metrics-scrape-token-placeholder",
}


def _parse_env_keys(path: Path) -> list[str]:
    keys: list[str] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key = line.split("=", 1)[0].strip()
        keys.append(key)
    return keys


def _run_compose_config(env_overrides: dict[str, str], *, profile: str | None = None) -> subprocess.CompletedProcess[str]:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", ""),
        **env_overrides,
    }
    cmd = ["docker", "compose", "-f", str(PROD_COMPOSE)]
    if profile:
        cmd.extend(["--profile", profile])
    cmd.extend(["config", "-q"])
    return subprocess.run(
        cmd,
        cwd=REPO_ROOT,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )


def test_prod_compose_config_succeeds_with_all_required_secrets() -> None:
    result = _run_compose_config(FULL_PROD_ENV)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "missing_key",
    [
        "REM_CREDENTIAL_ENCRYPTION_KEY",
        "REM_IDENTITY_HASH_KEY",
        "REM_RESOURCE_TICKET_SECRET",
        "REM_POSTGRES_PASSWORD",
        "REM_REDIS_PASSWORD",
        "REM_METRICS_SCRAPE_TOKEN",
    ],
)
def test_prod_compose_rejects_missing_or_empty_secret(missing_key: str) -> None:
    env_missing = {k: v for k, v in FULL_PROD_ENV.items() if k != missing_key}
    res_missing = _run_compose_config(env_missing, profile="local-db")
    assert res_missing.returncode != 0, f"Expected failure when {missing_key} missing"

    env_empty = {**FULL_PROD_ENV, missing_key: ""}
    res_empty = _run_compose_config(env_empty, profile="local-db")
    assert res_empty.returncode != 0, f"Expected failure when {missing_key} empty"


def test_prod_compose_forbids_dev_oidc_and_forwards_lease_seconds() -> None:
    text = PROD_COMPOSE.read_text(encoding="utf-8")
    assert "dev-oidc" not in text
    assert "/dev/token" not in text
    assert "local_oidc_dev_issuer" not in text
    assert "REM_SAGE_DESKTOP_JWKS_ALLOW_PRIVATE_URLS" not in text
    assert "REM_SAGE_WEB_OIDC_ALLOW_PRIVATE_URLS" not in text

    compose_data = yaml.safe_load(text)
    api_env = compose_data["x-api-environment"]
    env_keys = _parse_env_keys(ENV_EXAMPLE)
    assert "REM_VIDEO_PROJECT_EXECUTION_LEASE_SECONDS" in api_env
    assert "REM_VIDEO_PROJECT_EXECUTION_LEASE_SECONDS" in env_keys
    assert "REM_TRUSTED_PROXY_HOPS" in api_env
    assert "REM_TRUSTED_PROXY_HOPS" in env_keys


def test_production_startup_rejects_insecure_or_dev_oidc_jwks_uri(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pydantic import SecretStr

    from app.api.auth import validate_startup_security
    from app.settings import settings

    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(
        settings,
        "database_url",
        "postgresql+asyncpg://app:strong-prod-secret@db:5432/rem",
    )
    monkeypatch.setattr(
        settings,
        "credential_encryption_key",
        SecretStr("MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="),
    )
    monkeypatch.setattr(settings, "identity_hash_key", SecretStr("strong-hash-key"))
    monkeypatch.setattr(settings, "resource_ticket_secret", SecretStr("strong-ticket-secret"))
    monkeypatch.setattr(settings, "metrics_scrape_token", SecretStr("strong-metrics-token"))
    monkeypatch.setattr(settings, "redis_url", "redis://:strong-redis-secret@redis:6379/0")
    monkeypatch.setattr(settings, "break_glass_access_enabled", False)
    monkeypatch.setattr(settings, "sage_desktop_oidc_issuer", "https://auth.example.com/oidc")
    monkeypatch.setattr(settings, "sage_desktop_oidc_audience", "sv-agent")

    for bad_uri in (
        "http://auth.example.com/.well-known/jwks.json",
        "https://dev-oidc/.well-known/jwks.json",
        "https://dev-oidc:8090/.well-known/jwks.json",
        "https://sub.dev-oidc/.well-known/jwks.json",
    ):
        monkeypatch.setattr(settings, "sage_desktop_oidc_jwks_uri", bad_uri)
        with pytest.raises(RuntimeError):
            validate_startup_security(settings)


def test_prod_compose_has_no_local_development_default_password() -> None:
    text = PROD_COMPOSE.read_text(encoding="utf-8")
    assert "local-development-only" not in text


def test_env_example_has_no_duplicate_keys_and_prod_compose_forwards_all_tuning_vars() -> None:
    keys = _parse_env_keys(ENV_EXAMPLE)
    duplicates = sorted({k for k in keys if keys.count(k) > 1})
    assert duplicates == [], f"Duplicate keys in .env.example: {duplicates}"

    env_tuning = {k for k in keys if k in TUNING_VARS}
    compose_data = yaml.safe_load(PROD_COMPOSE.read_text(encoding="utf-8"))
    api_env = compose_data["x-api-environment"]
    compose_tuning = {k for k in api_env if k in TUNING_VARS}

    assert env_tuning == TUNING_VARS
    assert compose_tuning == env_tuning


def test_web_dockerfile_and_nginx_use_unprivileged_port_8080() -> None:
    dockerfile = WEB_DOCKERFILE.read_text(encoding="utf-8")
    nginx_conf = WEB_NGINX_CONF.read_text(encoding="utf-8")

    assert "FROM nginx:1.29-alpine" in dockerfile
    assert "USER nginx" in dockerfile
    assert "pid /tmp/nginx.pid;" in dockerfile
    assert "EXPOSE 8080" in dockerfile
    assert "EXPOSE 80\n" not in dockerfile
    assert "listen 8080;" in nginx_conf
    assert "listen 80;" not in nginx_conf


def test_frame_ancestors_defaults_to_none_in_deployment_configs() -> None:
    dockerfile = WEB_DOCKERFILE.read_text(encoding="utf-8")
    env_example = ENV_EXAMPLE.read_text(encoding="utf-8")
    prod_compose = PROD_COMPOSE.read_text(encoding="utf-8")
    dev_compose = (REPO_ROOT / "infra" / "docker-compose.yml").read_text(encoding="utf-8")
    reverse_proxy = (REPO_ROOT / "infra" / "reverse-proxy.example.conf").read_text(encoding="utf-8")

    assert "ENV REM_WEB_FRAME_ANCESTORS=\"'none'\"" in dockerfile
    assert "REM_WEB_FRAME_ANCESTORS='none'" in env_example
    assert "REM_WEB_FRAME_ANCESTORS: ${REM_WEB_FRAME_ANCESTORS:-'none'}" in prod_compose
    assert "REM_WEB_FRAME_ANCESTORS: ${REM_WEB_FRAME_ANCESTORS:-'none'}" in dev_compose
    assert "frame-ancestors 'none';" in reverse_proxy


def test_prod_compose_keeps_b9_avatar_dubbing_and_tenant_upload_disabled() -> None:
    compose_data = yaml.safe_load(PROD_COMPOSE.read_text(encoding="utf-8"))
    api_env = compose_data["x-api-environment"]
    assert str(api_env.get("REM_STUDIO_FEATURE_AVATAR_DUBBING")).lower() == "false"
    assert str(api_env.get("REM_AVATAR_TENANT_UPLOAD_ENABLED")).lower() == "false"
    assert str(api_env.get("REM_AVATAR_DUBBING_ENABLED_TARGET_REGIONS")) == "CN,US"


def test_ops_docs_contain_no_environment_metadata() -> None:
    forbidden_patterns = [
        r"video\.luteos\.com",
        r"sv-agent-prod-\d+",
        r"1258252677",
        r"\b22222\b",
        r"\.pem\b",
        r"zhoujian",
        r"lighthouse_ai_video_net",
        r"public-studio",
        r"\b(?!127\.0\.0\.1\b)(?:\d{1,3}\.){3}\d{1,3}\b",
    ]
    hits: list[str] = []
    for md_path in sorted(OPS_DOCS_DIR.glob("*.md")):
        content = md_path.read_text(encoding="utf-8")
        for pat in forbidden_patterns:
            for match in re.finditer(pat, content):
                line_no = content.count("\n", 0, match.start()) + 1
                hits.append(f"{md_path.name}:{line_no} matched /{pat}/")
    assert hits == [], f"Environment metadata leaked in docs/operations: {hits}"


def test_dev_and_prod_compose_workers_consume_all_video_queues() -> None:
    """B8 item #15: dev/prod compose workers and README must consume all video queues."""
    required_queues = {"video_interactive", "celery", "video_batch"}
    dev_compose = yaml.safe_load(
        (REPO_ROOT / "infra" / "docker-compose.yml").read_text(encoding="utf-8")
    )
    prod_compose = yaml.safe_load(PROD_COMPOSE.read_text(encoding="utf-8"))

    for label, data in (("dev", dev_compose), ("prod", prod_compose)):
        cmd = data["services"]["worker"]["command"]
        assert isinstance(cmd, list), f"{label} worker command must be a list"
        assert "-Q" in cmd, f"{label} worker missing -Q queue flag: {cmd}"
        q_idx = cmd.index("-Q")
        assert q_idx + 1 < len(cmd), f"{label} worker missing queue list after -Q"
        queues = {q.strip() for q in cmd[q_idx + 1].split(",") if q.strip()}
        assert required_queues.issubset(queues), f"{label} worker queues {queues} missing {required_queues}"

    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert "-Q video_interactive,celery,video_batch" in readme
