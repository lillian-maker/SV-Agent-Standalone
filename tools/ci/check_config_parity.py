from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import yaml  # type: ignore[import-untyped]

REPO_ROOT = Path(__file__).parents[2]
DEFAULT_ENV_EXAMPLE = REPO_ROOT / ".env.example"
DEFAULT_PROD_COMPOSE = REPO_ROOT / "infra" / "docker-compose.prod.yml"

REQUIRED_TUNING_VARS: tuple[str, ...] = (
    "REM_VIDEO_PROJECT_ASSET_MAX_BYTES",
    "REM_PROVIDER_TEST_TIMEOUT_SECONDS",
    "REM_OUTBOX_MAX_DELIVERY_ATTEMPTS",
    "REM_OUTBOX_MAX_DELIVERY_AGE_SECONDS",
    "REM_OUTBOX_RETRY_BASE_SECONDS",
    "REM_OUTBOX_RETRY_MAX_SECONDS",
)

COMPOSE_VAR_RE = re.compile(r"\$\{([A-Z0-9_]+)")


def parse_env_example_keys(path: Path) -> list[str]:
    keys: list[str] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key = line.split("=", 1)[0].strip()
        keys.append(key)
    return keys


def check_parity(env_example_path: Path, prod_compose_path: Path) -> list[str]:
    errors: list[str] = []

    if not env_example_path.is_file():
        return [f"Missing .env.example file: {env_example_path}"]
    if not prod_compose_path.is_file():
        return [f"Missing prod compose file: {prod_compose_path}"]

    env_keys = parse_env_example_keys(env_example_path)
    seen: set[str] = set()
    duplicates: list[str] = []
    for key in env_keys:
        if key in seen and key not in duplicates:
            duplicates.append(key)
        seen.add(key)
    if duplicates:
        errors.append(
            f"Duplicate keys in {env_example_path.name}: {', '.join(sorted(duplicates))}"
        )

    raw_compose = prod_compose_path.read_text(encoding="utf-8")
    compose_data = yaml.safe_load(raw_compose)
    if not isinstance(compose_data, dict):
        return [*errors, f"Invalid YAML mapping in {prod_compose_path.name}"]

    api_env = compose_data.get("x-api-environment")
    if not isinstance(api_env, dict):
        return [
            *errors,
            f"Missing mapping 'x-api-environment' in {prod_compose_path.name}",
        ]

    api_env_keys = {str(k) for k in api_env}
    required_set = set(REQUIRED_TUNING_VARS)

    missing_tuning_in_env = sorted(required_set - seen)
    if missing_tuning_in_env:
        errors.append(
            f"Required tuning vars missing from {env_example_path.name}: "
            f"{', '.join(missing_tuning_in_env)}"
        )

    missing_tuning_in_compose = sorted(required_set - api_env_keys)
    if missing_tuning_in_compose:
        errors.append(
            f"Required tuning vars not forwarded in {prod_compose_path.name} x-api-environment: "
            f"{', '.join(missing_tuning_in_compose)}"
        )

    undocumented_api_env = sorted(api_env_keys - seen)
    if undocumented_api_env:
        errors.append(
            f"Keys in {prod_compose_path.name} x-api-environment missing from "
            f"{env_example_path.name}: {', '.join(undocumented_api_env)}"
        )

    interpolated_vars = set(COMPOSE_VAR_RE.findall(raw_compose))
    undocumented_refs = sorted(interpolated_vars - seen)
    if undocumented_refs:
        errors.append(
            f"Variables interpolated in {prod_compose_path.name} missing from "
            f"{env_example_path.name}: {', '.join(undocumented_refs)}"
        )

    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify key parity between .env.example and infra/docker-compose.prod.yml."
    )
    parser.add_argument(
        "--env-example",
        type=Path,
        default=DEFAULT_ENV_EXAMPLE,
        help="Path to .env.example",
    )
    parser.add_argument(
        "--prod-compose",
        type=Path,
        default=DEFAULT_PROD_COMPOSE,
        help="Path to infra/docker-compose.prod.yml",
    )
    args = parser.parse_args(argv)

    errors = check_parity(args.env_example, args.prod_compose)
    if errors:
        print("[config-parity] FAIL", file=sys.stderr)
        for error in errors:
            print(f"  - {error}", file=sys.stderr)
        return 1

    env_count = len(parse_env_example_keys(args.env_example))
    compose_data = yaml.safe_load(args.prod_compose.read_text(encoding="utf-8"))
    api_env_count = len(compose_data["x-api-environment"])
    ref_count = len(
        set(COMPOSE_VAR_RE.findall(args.prod_compose.read_text(encoding="utf-8")))
    )
    print(
        f"[config-parity] PASS env_keys={env_count} duplicates=0 "
        f"x_api_env={api_env_count} interpolated={ref_count} "
        f"tuning_vars={len(REQUIRED_TUNING_VARS)}/{len(REQUIRED_TUNING_VARS)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
