from __future__ import annotations

import copy
import hashlib
import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker

REPO_ROOT = Path(__file__).resolve().parents[4]
PIN_PATH = REPO_ROOT / "contracts-pin.json"
SOUL_PIN_REL = "docs/contracts/contracts-pin.json"
_TRUTHY = {"1", "true", "yes"}
_ISO_DATETIME_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$"
)


class ContractRootError(AssertionError):
    """Raised when SOUL_CONTRACTS_ROOT or a pinned contract file cannot be loaded."""


def _missing_root_message(detail: str) -> str:
    return (
        f"{detail}\n"
        "Point SOUL_CONTRACTS_ROOT to the Sage-Native-soul repository root "
        "(the directory containing docs/contracts/contracts-pin.json):\n"
        '  export SOUL_CONTRACTS_ROOT="/path/to/Sage-Native-soul"\n'
        "  export SAGE_REQUIRE_CONTRACTS=1\n"
        "See docs/development/testing.md for details. "
        "Contract tests fail closed instead of skipping."
    )


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def is_contracts_required() -> bool:
    return os.environ.get("SAGE_REQUIRE_CONTRACTS", "").strip().lower() in _TRUTHY


def load_consumer_pin(pin_path: Path = PIN_PATH) -> dict[str, Any]:
    if not pin_path.is_file():
        raise ContractRootError(f"Consumer contracts pin missing: {pin_path}")
    data = json.loads(pin_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ContractRootError(f"Consumer contracts pin must be a JSON object: {pin_path}")
    return data


def get_soul_contracts_root() -> Path:
    raw = os.environ.get("SOUL_CONTRACTS_ROOT", "").strip()
    if not raw:
        raise ContractRootError(_missing_root_message("SOUL_CONTRACTS_ROOT is not set."))
    root = Path(raw).resolve()
    if not root.is_dir():
        raise ContractRootError(
            _missing_root_message(
                f"SOUL_CONTRACTS_ROOT does not exist or is not a directory: {root}"
            )
        )
    soul_pin_path = root / SOUL_PIN_REL
    if not soul_pin_path.is_file():
        raise ContractRootError(
            _missing_root_message(f"SOUL_CONTRACTS_ROOT is missing {SOUL_PIN_REL}: {soul_pin_path}")
        )
    return root


def _pinned_index(pin_path: Path = PIN_PATH) -> dict[str, dict[str, Any]]:
    pin = load_consumer_pin(pin_path)
    contracts = pin.get("contracts")
    if not isinstance(contracts, list):
        raise ContractRootError(f"Invalid contracts[] list in {pin_path}")
    index: dict[str, dict[str, Any]] = {}
    for row in contracts:
        if not isinstance(row, dict) or not isinstance(row.get("file"), str):
            raise ContractRootError(f"Malformed contract entry in {pin_path}: {row!r}")
        rel_file = row["file"]
        if rel_file in index:
            raise ContractRootError(f"Duplicate pinned contract entry: {rel_file}")
        index[rel_file] = row
    return index


def list_pinned_contracts(
    kind: str | None = None,
    *,
    pin_path: Path = PIN_PATH,
) -> list[dict[str, Any]]:
    pin = load_consumer_pin(pin_path)
    rows = pin.get("contracts", [])
    if not isinstance(rows, list):
        raise ContractRootError(f"Invalid contracts[] list in {pin_path}")
    if kind is None:
        return [dict(row) for row in rows]
    return [dict(row) for row in rows if row.get("kind") == kind]


def resolve_contract_path(
    relative_file: str,
    *,
    soul_root: Path | None = None,
    pin_path: Path = PIN_PATH,
    verify_hash: bool = True,
) -> Path:
    index = _pinned_index(pin_path)
    if relative_file not in index:
        raise ContractRootError(f"Contract path is not in {pin_path.name}: {relative_file}")
    root = soul_root.resolve() if soul_root is not None else get_soul_contracts_root()
    target = (root / relative_file).resolve()
    if not target.is_relative_to(root):
        raise ContractRootError(f"Contract path escapes SOUL_CONTRACTS_ROOT: {relative_file}")
    if not target.is_file():
        raise ContractRootError(f"Missing pinned contract file: {target}")
    if verify_hash:
        expected = index[relative_file].get("sha256")
        actual = sha256_hex(target.read_bytes())
        if actual != expected:
            raise ContractRootError(
                f"Contract hash mismatch for {relative_file}: expected={expected} actual={actual}"
            )
    return target


def load_contract_bytes(
    relative_file: str,
    *,
    soul_root: Path | None = None,
    pin_path: Path = PIN_PATH,
) -> bytes:
    return resolve_contract_path(
        relative_file,
        soul_root=soul_root,
        pin_path=pin_path,
        verify_hash=True,
    ).read_bytes()


def load_contract_text(
    relative_file: str,
    *,
    soul_root: Path | None = None,
    pin_path: Path = PIN_PATH,
) -> str:
    return load_contract_bytes(
        relative_file,
        soul_root=soul_root,
        pin_path=pin_path,
    ).decode("utf-8")


def load_contract_json(
    relative_file: str,
    *,
    soul_root: Path | None = None,
    pin_path: Path = PIN_PATH,
) -> Any:
    raw = load_contract_text(relative_file, soul_root=soul_root, pin_path=pin_path)
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ContractRootError(f"Invalid JSON in contract {relative_file}: {exc}") from exc


def load_schema(
    relative_file: str,
    *,
    soul_root: Path | None = None,
    pin_path: Path = PIN_PATH,
) -> dict[str, Any]:
    data = load_contract_json(relative_file, soul_root=soul_root, pin_path=pin_path)
    if not isinstance(data, dict):
        raise ContractRootError(f"Schema must be a JSON object: {relative_file}")
    return data


def _build_format_checker() -> FormatChecker:
    checker = FormatChecker()

    @checker.checks("date-time")
    def _check_datetime(value: object) -> bool:
        if not isinstance(value, str):
            return True
        if not _ISO_DATETIME_RE.match(value):
            return False
        try:
            datetime.fromisoformat(value)
        except ValueError:
            return False
        return True

    return checker


def check_schema(schema: dict[str, Any]) -> None:
    Draft202012Validator.check_schema(schema)


def build_validator(schema: dict[str, Any]) -> Draft202012Validator:
    return Draft202012Validator(schema, format_checker=_build_format_checker())


def apply_fixture_mutations(record: Any, mutations: list[dict[str, Any]]) -> Any:
    mutated = copy.deepcopy(record)
    for mutation in mutations:
        cursor = mutated
        path = mutation["path"]
        for segment in path[:-1]:
            cursor = cursor[segment]
        op = mutation["op"]
        key = path[-1]
        if op == "set":
            cursor[key] = mutation.get("value")
        elif op == "remove":
            cursor.pop(key, None)
        else:
            raise ValueError(f"Unsupported fixture mutation op: {op!r}")
    return mutated
