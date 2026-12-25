from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).parents[2]
DEFAULT_OUT = REPO_ROOT / "contracts-pin.json"
DEFAULT_SOUL_REPO = "https://github.com/zjgulai/Sage-Native-soul"
SOUL_PIN_REL = "docs/contracts/contracts-pin.json"
SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
SHA64_RE = re.compile(r"^[0-9a-f]{64}$")
CONTRACT_PATH_RE = re.compile(r"^docs/contracts/")


class PinGenerationError(ValueError):
    """Raised when generating or checking contracts-pin.json fails."""


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _valid_contract_path(file_path: str) -> bool:
    if not isinstance(file_path, str) or not CONTRACT_PATH_RE.match(file_path):
        return False
    if "\\" in file_path:
        return False
    return all(part not in {"", ".", ".."} for part in file_path.split("/"))


def _git_bytes(soul_root: Path, *args: str) -> bytes:
    proc = subprocess.run(
        ["git", "-C", str(soul_root), *args],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        stderr = proc.stderr.decode("utf-8", errors="replace").strip()
        raise PinGenerationError(
            f"git {' '.join(args)} failed in {soul_root}: {stderr}"
        )
    return proc.stdout


def build_consumer_pin(
    soul_root: Path,
    *,
    soul_repo: str = DEFAULT_SOUL_REPO,
) -> dict[str, Any]:
    soul_root = soul_root.resolve()
    soul_pin_path = soul_root / SOUL_PIN_REL
    if not soul_pin_path.is_file():
        raise PinGenerationError(f"SOUL_CONTRACTS_PIN_MISSING: {soul_pin_path}")

    soul_commit = _git_bytes(soul_root, "rev-parse", "HEAD").decode("utf-8").strip()
    if not SHA40_RE.match(soul_commit):
        raise PinGenerationError(
            f"SOUL_COMMIT_INVALID: expected 40-char lowercase hex, got {soul_commit!r}"
        )

    soul_pin_raw = soul_pin_path.read_bytes()
    soul_pin_blob = _git_bytes(soul_root, "show", f"{soul_commit}:{SOUL_PIN_REL}")
    if soul_pin_raw != soul_pin_blob:
        raise PinGenerationError(
            f"SOUL_PIN_DIRTY: {SOUL_PIN_REL} on disk differs from commit {soul_commit}"
        )

    try:
        soul_pin = json.loads(soul_pin_raw.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise PinGenerationError(f"SOUL_PIN_INVALID_JSON: {exc}") from exc

    if not isinstance(soul_pin, dict):
        raise PinGenerationError("SOUL_PIN_INVALID: root must be a JSON object")

    pin_format = soul_pin.get("pin_format")
    contract_epoch = soul_pin.get("contract_epoch")
    compatibility_matrix_ref = soul_pin.get("compatibility_matrix_ref")
    generated_at = soul_pin.get("generated_at")
    raw_contracts = soul_pin.get("contracts")

    for field_name, value in (
        ("pin_format", pin_format),
        ("contract_epoch", contract_epoch),
        ("compatibility_matrix_ref", compatibility_matrix_ref),
        ("generated_at", generated_at),
    ):
        if not isinstance(value, str) or not value.strip():
            raise PinGenerationError(f"SOUL_PIN_MISSING_FIELD: {field_name}")

    if not isinstance(raw_contracts, list) or not raw_contracts:
        raise PinGenerationError(
            "SOUL_PIN_INVALID: contracts must be a non-empty array"
        )

    seen_files: set[str] = set()
    contracts: list[dict[str, str]] = []
    for index, row in enumerate(raw_contracts):
        if not isinstance(row, dict):
            raise PinGenerationError(
                f"INVALID_CONTRACT_ROW[{index}]: entry must be an object"
            )
        rel_file = row.get("file")
        expected_sha = row.get("sha256")
        if not isinstance(rel_file, str) or not _valid_contract_path(rel_file):
            raise PinGenerationError(f"INVALID_CONTRACT_PATH[{index}]: {rel_file!r}")
        if not isinstance(expected_sha, str) or not SHA64_RE.match(expected_sha):
            raise PinGenerationError(
                f"INVALID_CONTRACT_SHA256[{rel_file}]: {expected_sha!r}"
            )
        if rel_file in seen_files:
            raise PinGenerationError(f"DUPLICATE_CONTRACT_ENTRY: {rel_file}")
        seen_files.add(rel_file)

        disk_path = soul_root / rel_file
        if not disk_path.is_file():
            raise PinGenerationError(f"MISSING_CONTRACT_FILE: {rel_file}")
        disk_bytes = disk_path.read_bytes()
        disk_sha = sha256_hex(disk_bytes)
        if disk_sha != expected_sha:
            raise PinGenerationError(
                f"DISK_HASH_MISMATCH: {rel_file} expected={expected_sha} actual={disk_sha}"
            )

        blob_bytes = _git_bytes(soul_root, "show", f"{soul_commit}:{rel_file}")
        blob_sha = sha256_hex(blob_bytes)
        if blob_sha != expected_sha:
            raise PinGenerationError(
                f"COMMIT_HASH_MISMATCH: {rel_file} commit={soul_commit} "
                f"expected={expected_sha} actual={blob_sha}"
            )

        entry: dict[str, str] = {
            "file": rel_file,
            "kind": str(row.get("kind", "")),
            "contract_version": str(row.get("contract_version", "")),
            "sha256": expected_sha,
        }
        schema_ref = row.get("schema_ref")
        if isinstance(schema_ref, str) and schema_ref.strip():
            entry["schema_ref"] = schema_ref
        contracts.append(entry)

    return {
        "pin_format": pin_format,
        "contract_epoch": contract_epoch,
        "pin_state": "pinned",
        "soul_repo": soul_repo,
        "soul_commit": soul_commit,
        "soul_pin_sha256": sha256_hex(soul_pin_raw),
        "compatibility_matrix_ref": compatibility_matrix_ref,
        "generated_at": generated_at,
        "contracts": contracts,
    }


def render_pin_json(pin: dict[str, Any]) -> str:
    return json.dumps(pin, indent=2, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Generate or check repo-root contracts-pin.json from a clean "
            "Sage-Native-soul Git checkout."
        )
    )
    parser.add_argument(
        "--soul-root",
        type=Path,
        default=None,
        help="Path to Sage-Native-soul checkout (defaults to $SOUL_CONTRACTS_ROOT).",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_OUT,
        help="Output path for contracts-pin.json.",
    )
    parser.add_argument(
        "--soul-repo",
        default=DEFAULT_SOUL_REPO,
        help="Canonical Sage-Native-soul repository URL.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify existing --out matches freshly generated bytes identically.",
    )
    args = parser.parse_args(argv)

    soul_root = args.soul_root
    if soul_root is None:
        env_root = os.environ.get("SOUL_CONTRACTS_ROOT", "").strip()
        if not env_root:
            print(
                "[generate-contracts-pin] FAIL: pass --soul-root or set SOUL_CONTRACTS_ROOT",
                file=sys.stderr,
            )
            return 2
        soul_root = Path(env_root)

    try:
        pin = build_consumer_pin(soul_root, soul_repo=args.soul_repo)
        rendered = render_pin_json(pin)
    except PinGenerationError as exc:
        print(f"[generate-contracts-pin] FAIL: {exc}", file=sys.stderr)
        return 1

    if args.check:
        if not args.out.is_file():
            print(
                f"[generate-contracts-pin] FAIL: missing pin file {args.out}",
                file=sys.stderr,
            )
            return 1
        existing = args.out.read_text(encoding="utf-8")
        if existing != rendered:
            print(
                f"[generate-contracts-pin] FAIL: {args.out} is out of date with {soul_root}",
                file=sys.stderr,
            )
            return 1
        print(
            f"[generate-contracts-pin] PASS: {args.out} matches "
            f"{len(pin['contracts'])} contracts at {pin['soul_commit'][:8]}"
        )
        return 0

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(rendered, encoding="utf-8")
    print(
        f"[generate-contracts-pin] WROTE {args.out} "
        f"({len(pin['contracts'])} contracts, epoch={pin['contract_epoch']}, "
        f"soul_commit={pin['soul_commit'][:8]})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
