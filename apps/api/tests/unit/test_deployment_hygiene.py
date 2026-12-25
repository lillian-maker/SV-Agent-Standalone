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
}

FULL_PROD_ENV = {
    "REM_CREDENTIAL_ENCRYPTION_KEY": "MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=",
    "REM_SETTINGS_WRITE_TOKEN": "prod-settings-write-token-placeholder",
    "REM_ACCESS_TOKEN": "prod-access-token-placeholder",
    "REM_ACCESS_TOKEN_TENANT_ID": "11111111-1111-4111-8111-111111111111",
    "REM_POSTGRES_PASSWORD": "prod-postgres-password-placeholder",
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
        "REM_SETTINGS_WRITE_TOKEN",
        "REM_ACCESS_TOKEN",
        "REM_ACCESS_TOKEN_TENANT_ID",
        "REM_POSTGRES_PASSWORD",
    ],
)
def test_prod_compose_rejects_missing_or_empty_secret(missing_key: str) -> None:
    env_missing = {k: v for k, v in FULL_PROD_ENV.items() if k != missing_key}
    res_missing = _run_compose_config(env_missing, profile="local-db")
    assert res_missing.returncode != 0, f"Expected failure when {missing_key} missing"

    env_empty = {**FULL_PROD_ENV, missing_key: ""}
    res_empty = _run_compose_config(env_empty, profile="local-db")
    assert res_empty.returncode != 0, f"Expected failure when {missing_key} empty"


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
