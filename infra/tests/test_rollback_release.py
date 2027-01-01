from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).parents[2]
ROLLBACK_SCRIPT = REPO_ROOT / "infra" / "ops" / "rollback_release.sh"


def _make_executable(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def _setup_shims(
    tmp_path: Path,
    *,
    services: str = "postgres\nredis\nmigrate\napi\nworker\nreconciler\nweb\nmcp-gateway\n",
    fail_url_substring: str = "",
) -> tuple[dict[str, str], Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    curl_log = tmp_path / "curl.log"
    docker_log = tmp_path / "docker.log"

    _make_executable(
        bin_dir / "docker",
        f"""#!/usr/bin/env bash
set -euo pipefail
printf '%s\\n' "$*" >> "{docker_log}"
if [[ "$*" == *"config --services"* ]]; then
  cat <<'EOF'
{services}EOF
  exit 0
fi
exit 0
""",
    )
    _make_executable(
        bin_dir / "curl",
        f"""#!/usr/bin/env bash
set -euo pipefail
url=""
for arg in "$@"; do
  url="$arg"
done
printf '%s\\n' "$url" >> "{curl_log}"
if [[ -n "{fail_url_substring}" && "$url" == *"{fail_url_substring}"* ]]; then
  exit 22
fi
exit 0
""",
    )

    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    return env, curl_log


def _write_env_file(tmp_path: Path, content: str) -> Path:
    env_file = tmp_path / ".env"
    env_file.write_text(content, encoding="utf-8")
    return env_file


def test_help_documents_default_mcp_health_check() -> None:
    proc = subprocess.run(
        ["bash", str(ROLLBACK_SCRIPT), "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    combined = proc.stdout + proc.stderr
    assert "--mcp-health-url" in combined
    assert "REM_MCP_BIND_PORT" in combined
    assert "8081" in combined
    assert "/health/live" in combined


def test_defaults_mcp_health_url_from_env_file_bind_port(tmp_path: Path) -> None:
    env, curl_log = _setup_shims(tmp_path)
    env_file = _write_env_file(
        tmp_path,
        "REM_IMAGE_TAG=sha-v2\n"
        "# REM_MCP_BIND_PORT=9999\n"
        "REM_MCP_BIND_PORT=16080\n"
        'export REM_MCP_BIND_PORT="16081"\n',
    )

    proc = subprocess.run(
        [
            "bash",
            str(ROLLBACK_SCRIPT),
            "--to-tag",
            "sha-v1",
            "--env-file",
            str(env_file),
            "--health-url",
            "http://127.0.0.1:16080/health/ready",
            "--timeout",
            "3",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "ROLLBACK_OK tag=sha-v1" in proc.stdout
    urls = curl_log.read_text(encoding="utf-8").splitlines()
    assert "http://127.0.0.1:16081/health/live" in urls
    assert "http://127.0.0.1:9999/health/live" not in urls
    assert "http://127.0.0.1:16080/health/live" not in urls


def test_defaults_mcp_health_url_to_8081_when_port_absent_or_empty(
    tmp_path: Path,
) -> None:
    for case_name, extra in (("absent", ""), ("empty", "REM_MCP_BIND_PORT=\n")):
        case_dir = tmp_path / case_name
        case_dir.mkdir()
        env, curl_log = _setup_shims(case_dir)
        env_file = _write_env_file(case_dir, f"REM_IMAGE_TAG=sha-v2\n{extra}")

        proc = subprocess.run(
            [
                "bash",
                str(ROLLBACK_SCRIPT),
                "--to-tag",
                "sha-v1",
                "--env-file",
                str(env_file),
                "--health-url",
                "http://127.0.0.1:16080/health/ready",
                "--timeout",
                "3",
            ],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"{case_name}: {proc.stderr}"
        urls = curl_log.read_text(encoding="utf-8").splitlines()
        assert "http://127.0.0.1:8081/health/live" in urls, f"{case_name}: {urls}"


def test_explicit_mcp_health_url_overrides_env_file_port(tmp_path: Path) -> None:
    env, curl_log = _setup_shims(tmp_path)
    env_file = _write_env_file(
        tmp_path, "REM_IMAGE_TAG=sha-v2\nREM_MCP_BIND_PORT=16081\n"
    )

    proc = subprocess.run(
        [
            "bash",
            str(ROLLBACK_SCRIPT),
            "--to-tag",
            "sha-v1",
            "--env-file",
            str(env_file),
            "--health-url",
            "http://127.0.0.1:16080/health/ready",
            "--mcp-health-url",
            "http://127.0.0.1:19999/health/live",
            "--timeout",
            "3",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    urls = curl_log.read_text(encoding="utf-8").splitlines()
    assert "http://127.0.0.1:19999/health/live" in urls
    assert "http://127.0.0.1:16081/health/live" not in urls


def test_rollback_fails_when_default_mcp_health_check_fails(tmp_path: Path) -> None:
    env, curl_log = _setup_shims(
        tmp_path, fail_url_substring="127.0.0.1:16081/health/live"
    )
    env_file = _write_env_file(
        tmp_path, "REM_IMAGE_TAG=sha-v2\nREM_MCP_BIND_PORT=16081\n"
    )

    proc = subprocess.run(
        [
            "bash",
            str(ROLLBACK_SCRIPT),
            "--to-tag",
            "sha-v1",
            "--env-file",
            str(env_file),
            "--health-url",
            "http://127.0.0.1:16080/health/ready",
            "--timeout",
            "1",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 1
    assert "mcp_ok=0" in proc.stderr
    urls = curl_log.read_text(encoding="utf-8").splitlines()
    assert "http://127.0.0.1:16081/health/live" in urls


def test_skips_mcp_health_check_when_compose_omits_mcp_gateway(tmp_path: Path) -> None:
    env, curl_log = _setup_shims(
        tmp_path,
        services="postgres\nredis\nmigrate\napi\nworker\nreconciler\nweb\n",
    )
    env_file = _write_env_file(tmp_path, "REM_IMAGE_TAG=sha-v2\n")

    proc = subprocess.run(
        [
            "bash",
            str(ROLLBACK_SCRIPT),
            "--to-tag",
            "sha-v1",
            "--env-file",
            str(env_file),
            "--health-url",
            "http://127.0.0.1:16080/health/ready",
            "--timeout",
            "3",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    urls = curl_log.read_text(encoding="utf-8").splitlines()
    assert all("/health/live" not in u for u in urls)
