from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_IGNORES_PATH = Path(__file__).resolve().parent / "pip_audit_ignores.json"
ADVISORY_ID_RE = re.compile(r"^(?:PYSEC|GHSA|CVE)-[A-Za-z0-9-]+$")
REQUIRED_ENTRY_FIELDS = ("id", "reason", "reachability", "expires_on")


def _validate_entry(
    entry: Any,
    index: int,
    *,
    seen_ids: set[str],
    effective_today: date,
) -> dict[str, str]:
    if not isinstance(entry, dict):
        raise TypeError(f"ignores[{index}] must be an object")

    cleaned: dict[str, str] = {}
    for field in REQUIRED_ENTRY_FIELDS:
        raw = entry.get(field)
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError(f"ignores[{index}].{field} must be a non-empty string")
        cleaned[field] = raw.strip()

    advisory_id = cleaned["id"]
    if not ADVISORY_ID_RE.fullmatch(advisory_id):
        raise ValueError(
            f"ignores[{index}].id {advisory_id!r} must match {ADVISORY_ID_RE.pattern}"
        )
    if advisory_id in seen_ids:
        raise ValueError(f"Duplicate advisory id in ignore list: {advisory_id!r}")
    seen_ids.add(advisory_id)

    expires_raw = cleaned["expires_on"]
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", expires_raw):
        raise ValueError(
            f"ignores[{index}].expires_on {expires_raw!r} must be YYYY-MM-DD"
        )
    expires_on = date.fromisoformat(expires_raw)
    if expires_on < effective_today:
        raise ValueError(
            f"ignores[{index}] ({advisory_id}) expired on {expires_raw} "
            f"(today={effective_today.isoformat()})"
        )

    return cleaned


def load_and_validate_ignores(
    path: Path = DEFAULT_IGNORES_PATH,
    *,
    today: date | None = None,
) -> list[dict[str, str]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise TypeError("pip-audit ignore list root must be an object")
    if data.get("schema_version") != 1:
        raise ValueError("pip-audit ignore list schema_version must be 1")
    raw_ignores = data.get("ignores")
    if not isinstance(raw_ignores, list):
        raise TypeError("pip-audit ignore list 'ignores' must be a list")

    effective_today = today or datetime.now(tz=UTC).date()
    seen_ids: set[str] = set()
    return [
        _validate_entry(entry, idx, seen_ids=seen_ids, effective_today=effective_today)
        for idx, entry in enumerate(raw_ignores)
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate pip-audit ignore list and emit --ignore-vuln flags for main-full."
    )
    parser.add_argument("--path", type=Path, default=DEFAULT_IGNORES_PATH)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--pip-audit-args", action="store_true")
    args = parser.parse_args(argv)

    try:
        entries = load_and_validate_ignores(args.path)
    except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
        print(f"[pip-audit-ignores] FAIL: {exc}", file=sys.stderr)
        return 1

    if args.check:
        print(f"PASS: pip-audit ignore list valid (entries={len(entries)})")
        return 0

    if entries:
        print(" ".join(f"--ignore-vuln {entry['id']}" for entry in entries))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
