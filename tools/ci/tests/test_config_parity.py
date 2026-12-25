from __future__ import annotations

import io
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from tools.ci.check_config_parity import (
    DEFAULT_ENV_EXAMPLE,
    DEFAULT_PROD_COMPOSE,
    PROD_API_ENV_EXEMPTIONS,
    REQUIRED_TUNING_VARS,
    main,
)

ACC_002_FORWARDED_VARS: dict[str, str] = {
    "REM_COS_PRESIGN_TTL_SECONDS": "${REM_COS_PRESIGN_TTL_SECONDS:-900}",
    "REM_COS_MOTION_REFERENCE_PRESIGN_TTL_SECONDS": (
        "${REM_COS_MOTION_REFERENCE_PRESIGN_TTL_SECONDS:-86400}"
    ),
    "REM_MEDIA_DOWNLOAD_MAX_BYTES": "${REM_MEDIA_DOWNLOAD_MAX_BYTES:-536870912}",
    "REM_TTS_MAX_AUDIO_BYTES": "${REM_TTS_MAX_AUDIO_BYTES:-20971520}",
    "REM_MEDIA_CONTACT_SHEET_TIMEOUT_SECONDS": (
        "${REM_MEDIA_CONTACT_SHEET_TIMEOUT_SECONDS:-15}"
    ),
}


def _write_valid_pair(root: Path) -> tuple[Path, Path]:
    env_lines = [
        "REM_DATABASE_URL=postgresql+asyncpg://user:pass@localhost:5432/db",
        "REM_POSTGRES_PASSWORD=",
        "REM_WEB_BIND_PORT=8080",
        *[f"{key}=1" for key in REQUIRED_TUNING_VARS],
    ]
    compose_lines = [
        "x-api-environment: &api-environment",
        "  REM_DATABASE_URL: ${REM_DATABASE_URL:-}",
        *[f"  {key}: ${{{key}:-1}}" for key in REQUIRED_TUNING_VARS],
        "services:",
        "  postgres:",
        "    environment:",
        "      POSTGRES_PASSWORD: ${REM_POSTGRES_PASSWORD:?required}",
        "  web:",
        "    ports:",
        '      - "127.0.0.1:${REM_WEB_BIND_PORT:-8080}:8080"',
    ]
    env_path = root / ".env.example"
    compose_path = root / "docker-compose.prod.yml"
    env_path.write_text("\n".join(env_lines) + "\n", encoding="utf-8")
    compose_path.write_text("\n".join(compose_lines) + "\n", encoding="utf-8")
    return env_path, compose_path


def _run_cli(env_path: Path, compose_path: Path) -> tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(
            ["--env-example", str(env_path), "--prod-compose", str(compose_path)]
        )
    return code, out.getvalue(), err.getvalue()


class ConfigParityTests(unittest.TestCase):
    def test_repo_files_pass_parity_check(self) -> None:
        out = io.StringIO()
        err = io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main([])
        self.assertEqual(code, 0, err.getvalue())
        self.assertIn("[config-parity] PASS", out.getvalue())

    def test_valid_synthetic_pair_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_path, compose_path = _write_valid_pair(Path(tmp))
            code, out, err = _run_cli(env_path, compose_path)
            self.assertEqual(code, 0, err)
            self.assertIn("duplicates=0", out)

    def test_duplicate_key_in_env_example_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_path, compose_path = _write_valid_pair(Path(tmp))
            env_path.write_text(
                env_path.read_text(encoding="utf-8") + "REM_DATABASE_URL=\n",
                encoding="utf-8",
            )
            code, _, err = _run_cli(env_path, compose_path)
            self.assertEqual(code, 1)
            self.assertIn("Duplicate keys", err)
            self.assertIn("REM_DATABASE_URL", err)

    def test_missing_tuning_var_in_compose_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_path, compose_path = _write_valid_pair(Path(tmp))
            target = REQUIRED_TUNING_VARS[0]
            filtered = [
                line
                for line in compose_path.read_text(encoding="utf-8").splitlines()
                if not line.strip().startswith(f"{target}:")
            ]
            compose_path.write_text("\n".join(filtered) + "\n", encoding="utf-8")
            code, _, err = _run_cli(env_path, compose_path)
            self.assertEqual(code, 1)
            self.assertIn("not forwarded", err)
            self.assertIn(target, err)

    def test_missing_tuning_var_in_env_example_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_path, compose_path = _write_valid_pair(Path(tmp))
            target = REQUIRED_TUNING_VARS[-1]
            filtered = [
                line
                for line in env_path.read_text(encoding="utf-8").splitlines()
                if not line.startswith(f"{target}=")
            ]
            env_path.write_text("\n".join(filtered) + "\n", encoding="utf-8")
            code, _, err = _run_cli(env_path, compose_path)
            self.assertEqual(code, 1)
            self.assertIn("missing from .env.example", err)
            self.assertIn(target, err)

    def test_unknown_key_in_compose_x_api_env_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_path, compose_path = _write_valid_pair(Path(tmp))
            text = compose_path.read_text(encoding="utf-8").replace(
                "services:",
                "  REM_UNDOCUMENTED_TYPO_VAR: foo\nservices:",
            )
            compose_path.write_text(text, encoding="utf-8")
            code, _, err = _run_cli(env_path, compose_path)
            self.assertEqual(code, 1)
            self.assertIn("REM_UNDOCUMENTED_TYPO_VAR", err)

    def test_unknown_interpolated_var_in_compose_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_path, compose_path = _write_valid_pair(Path(tmp))
            compose_path.write_text(
                compose_path.read_text(encoding="utf-8")
                + '      - "${REM_UNKNOWN_PORT:-9999}:9999"\n',
                encoding="utf-8",
            )
            code, _, err = _run_cli(env_path, compose_path)
            self.assertEqual(code, 1)
            self.assertIn("REM_UNKNOWN_PORT", err)

    def test_removing_any_acc002_var_from_real_prod_compose_fails(self) -> None:
        compose_lines = DEFAULT_PROD_COMPOSE.read_text(encoding="utf-8").splitlines()
        for target in ACC_002_FORWARDED_VARS:
            with self.subTest(target=target), tempfile.TemporaryDirectory() as tmp:
                filtered = [
                    line
                    for line in compose_lines
                    if not line.strip().startswith(f"{target}:")
                ]
                self.assertEqual(
                    len(compose_lines) - len(filtered),
                    1,
                    f"Expected {target} to appear exactly once in prod compose",
                )
                temp_compose = Path(tmp) / "docker-compose.prod.yml"
                temp_compose.write_text("\n".join(filtered) + "\n", encoding="utf-8")
                code, _, err = _run_cli(DEFAULT_ENV_EXAMPLE, temp_compose)
                self.assertEqual(code, 1)
                self.assertIn("not forwarded", err)
                self.assertIn(target, err)

    def test_acc002_vars_forwarded_once_with_expected_defaults(self) -> None:
        compose_lines = DEFAULT_PROD_COMPOSE.read_text(encoding="utf-8").splitlines()
        for target, expected_expr in ACC_002_FORWARDED_VARS.items():
            matches = [
                line.strip()
                for line in compose_lines
                if line.strip().startswith(f"{target}:")
            ]
            self.assertEqual(matches, [f"{target}: {expected_expr}"])

    def test_exemptions_have_reasons_and_do_not_fail(self) -> None:
        for key, reason in PROD_API_ENV_EXEMPTIONS.items():
            self.assertTrue(reason.strip(), f"Empty exemption reason for {key}")
        with tempfile.TemporaryDirectory() as tmp:
            env_path, compose_path = _write_valid_pair(Path(tmp))
            env_path.write_text(
                env_path.read_text(encoding="utf-8")
                + "REM_ALLOW_PRIVATE_PROVIDER_BASE_URLS=false\n",
                encoding="utf-8",
            )
            code, _, err = _run_cli(env_path, compose_path)
            self.assertEqual(code, 0, err)

    def test_non_exempt_env_example_key_missing_from_compose_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_path, compose_path = _write_valid_pair(Path(tmp))
            env_path.write_text(
                env_path.read_text(encoding="utf-8") + "REM_UNFORWARDED_TEST_VAR=42\n",
                encoding="utf-8",
            )
            code, _, err = _run_cli(env_path, compose_path)
            self.assertEqual(code, 1)
            self.assertIn("not forwarded", err)
            self.assertIn("REM_UNFORWARDED_TEST_VAR", err)

    def test_exempted_key_forwarded_in_compose_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_path, compose_path = _write_valid_pair(Path(tmp))
            env_path.write_text(
                env_path.read_text(encoding="utf-8")
                + "REM_ALLOW_PRIVATE_PROVIDER_BASE_URLS=false\n",
                encoding="utf-8",
            )
            compose_text = compose_path.read_text(encoding="utf-8").replace(
                "services:",
                "  REM_ALLOW_PRIVATE_PROVIDER_BASE_URLS: "
                "${REM_ALLOW_PRIVATE_PROVIDER_BASE_URLS:-false}\nservices:",
            )
            compose_path.write_text(compose_text, encoding="utf-8")
            code, _, err = _run_cli(env_path, compose_path)
            self.assertEqual(code, 1)
            self.assertIn("Exempted keys must not be forwarded", err)
            self.assertIn("REM_ALLOW_PRIVATE_PROVIDER_BASE_URLS", err)


if __name__ == "__main__":
    unittest.main()
