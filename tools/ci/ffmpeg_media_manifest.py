from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).parents[2]
DEFAULT_MANIFEST = REPO_ROOT / "tools" / "ci" / "ffmpeg_media_tests.json"


def load_manifest(path: Path = DEFAULT_MANIFEST) -> tuple[list[str], list[str]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise TypeError("FFmpeg media manifest root must be an object")
    if data.get("schema_version") != 1:
        raise ValueError("FFmpeg media manifest schema_version must be 1")
    files = data.get("files")
    required = data.get("required_tests")
    if (
        not isinstance(files, list)
        or not files
        or not all(isinstance(f, str) and f.strip() for f in files)
    ):
        raise ValueError(
            "FFmpeg media manifest 'files' must be a non-empty list of strings"
        )
    if (
        not isinstance(required, list)
        or not required
        or not all(isinstance(t, str) and t.strip() for t in required)
    ):
        raise ValueError(
            "FFmpeg media manifest 'required_tests' must be a non-empty list of strings"
        )
    return [f.strip() for f in files], [t.strip() for t in required]


def validate_manifest(
    manifest_path: Path = DEFAULT_MANIFEST, repo_root: Path = REPO_ROOT
) -> list[str]:
    files, required = load_manifest(manifest_path)
    errors: list[str] = []
    discovered_tests: set[str] = set()
    for rel in files:
        full = repo_root / rel
        if not full.is_file():
            errors.append(f"Missing media test file: {rel}")
            continue
        tree = ast.parse(full.read_text(encoding="utf-8"), filename=rel)
        for node in ast.walk(tree):
            if isinstance(
                node, (ast.FunctionDef, ast.AsyncFunctionDef)
            ) and node.name.startswith("test_"):
                discovered_tests.add(node.name)
    for test_name in required:
        if test_name not in discovered_tests:
            errors.append(
                f"Required media test not found in manifest files: {test_name}"
            )
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Emit pytest --ignore or zero-skip --require-executed flags from the single FFmpeg media test manifest."
    )
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--pytest-ignore-args", action="store_true")
    mode.add_argument("--require-executed-args", action="store_true")
    args = parser.parse_args(argv)

    try:
        files, required = load_manifest(args.manifest)
    except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
        print(f"[ffmpeg-manifest] FAIL: {exc}", file=sys.stderr)
        return 1

    if args.check:
        errors = validate_manifest(args.manifest, REPO_ROOT)
        if errors:
            for err in errors:
                print(f"[ffmpeg-manifest] FAIL: {err}", file=sys.stderr)
            return 1
        print(
            f"[ffmpeg-manifest] PASS files={len(files)} required_tests={len(required)}"
        )
        return 0

    if args.pytest_ignore_args:
        print(" ".join(f"--ignore={f}" for f in files))
        return 0

    print(" ".join(f"--require-executed {t}" for t in required))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
