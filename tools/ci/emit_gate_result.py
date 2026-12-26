from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from tools.ci.check_zero_skips import (
    ParsedReport,
    parse_junit,
    parse_playwright_json,
    parse_vitest_json,
)

SCHEMA_VERSION = "sv-agent-gate-result-v1"


def _suite_entry(name: str, report: ParsedReport) -> dict[str, Any]:
    passed = len(report.passed)
    failed = len(report.failed)
    skipped = len(report.skipped)
    total = passed + failed + skipped
    ok = total > 0 and failed == 0 and skipped == 0 and len(report.header_errors) == 0
    return {
        "name": name,
        "ok": ok,
        "total": total,
        "passed": passed,
        "failed": failed,
        "skipped": skipped,
    }


def _parse_named_path(raw: str) -> tuple[str, Path]:
    if "=" not in raw:
        raise ValueError(f"Expected NAME=PATH, got {raw!r}")
    name, path_str = raw.split("=", 1)
    name = name.strip()
    path_str = path_str.strip()
    if not name or not path_str:
        raise ValueError(f"Expected non-empty NAME=PATH, got {raw!r}")
    return name, Path(path_str)


def _parse_stage(raw: str) -> dict[str, Any]:
    if "=" not in raw:
        raise ValueError(f"Expected NAME=pass|fail, got {raw!r}")
    name, status = raw.split("=", 1)
    name = name.strip()
    status = status.strip().lower()
    if not name or status not in {"pass", "fail"}:
        raise ValueError(f"Expected NAME=pass|fail, got {raw!r}")
    ok = status == "pass"
    return {
        "name": name,
        "ok": ok,
        "total": 1,
        "passed": 1 if ok else 0,
        "failed": 0 if ok else 1,
        "skipped": 0,
    }


def build_gate_result(
    *,
    pin_path: Path,
    pin_ok: bool,
    backend_junit: Path,
    frontend_json: Path,
    infra_junit: Path,
    mode: str = "ci",
    scope: str = "SV-Agent",
    extra_junits: list[tuple[str, Path]] | None = None,
    extra_vitests: list[tuple[str, Path]] | None = None,
    extra_playwrights: list[tuple[str, Path]] | None = None,
    stages: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    pin_data = json.loads(pin_path.read_text(encoding="utf-8"))
    if not isinstance(pin_data, dict):
        raise TypeError(f"Expected JSON object in {pin_path}")

    pin_suite: dict[str, Any] = {
        "name": "pin",
        "ok": bool(pin_ok),
        "total": 1,
        "passed": 1 if pin_ok else 0,
        "failed": 0 if pin_ok else 1,
        "skipped": 0,
    }
    backend_suite = _suite_entry("backend-contracts", parse_junit(backend_junit))
    frontend_suite = _suite_entry(
        "frontend-contracts", parse_vitest_json(frontend_json)
    )
    infra_suite = _suite_entry("infra-contracts", parse_junit(infra_junit))

    suites: list[dict[str, Any]] = [
        pin_suite,
        backend_suite,
        frontend_suite,
        infra_suite,
    ]
    for name, path in extra_junits or []:
        suites.append(_suite_entry(name, parse_junit(path)))
    for name, path in extra_vitests or []:
        suites.append(_suite_entry(name, parse_vitest_json(path)))
    for name, path in extra_playwrights or []:
        suites.append(_suite_entry(name, parse_playwright_json(path)))
    suites.extend(stages or [])

    summary = {
        "total": sum(int(s["total"]) for s in suites),
        "passed": sum(int(s["passed"]) for s in suites),
        "failed": sum(int(s["failed"]) for s in suites),
        "skipped": sum(int(s["skipped"]) for s in suites),
    }
    overall_ok = (
        all(bool(s["ok"]) for s in suites)
        and summary["failed"] == 0
        and summary["skipped"] == 0
    )

    return {
        "schema_version": SCHEMA_VERSION,
        "ok": overall_ok,
        "scope": scope,
        "mode": mode,
        "requireNoSkip": True,
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "contract_epoch": str(pin_data.get("contract_epoch", "")),
        "soul_commit": pin_data.get("soul_commit"),
        "soul_pin_sha256": str(pin_data.get("soul_pin_sha256", "")),
        "summary": summary,
        "suites": suites,
    }


def emit_gate_result(report: dict[str, Any], out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Emit sv-agent-gate-result-v1 JSON aligned with Sage D-79 consumers."
    )
    parser.add_argument("--pin", required=True, type=Path)
    pin_group = parser.add_mutually_exclusive_group(required=True)
    pin_group.add_argument("--pin-ok", action="store_true")
    pin_group.add_argument("--pin-failed", action="store_true")
    parser.add_argument("--backend-junit", required=True, type=Path)
    parser.add_argument("--frontend-json", required=True, type=Path)
    parser.add_argument("--infra-junit", required=True, type=Path)
    parser.add_argument(
        "--extra-junit",
        action="append",
        default=[],
        help="Additional JUnit suite in NAME=PATH form (repeatable).",
    )
    parser.add_argument(
        "--extra-vitest",
        action="append",
        default=[],
        help="Additional Vitest JSON suite in NAME=PATH form (repeatable).",
    )
    parser.add_argument(
        "--extra-playwright",
        action="append",
        default=[],
        help="Additional Playwright JSON suite in NAME=PATH form (repeatable).",
    )
    parser.add_argument(
        "--stage",
        action="append",
        default=[],
        help="Discrete check result in NAME=pass|fail form (repeatable).",
    )
    parser.add_argument(
        "--mode",
        default="ci",
        choices=("ci", "local", "pr-quick", "main-full"),
    )
    parser.add_argument("--scope", default="SV-Agent")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)

    try:
        extra_junits = [_parse_named_path(item) for item in args.extra_junit]
        extra_vitests = [_parse_named_path(item) for item in args.extra_vitest]
        extra_playwrights = [_parse_named_path(item) for item in args.extra_playwright]
        stages = [_parse_stage(item) for item in args.stage]
        report = build_gate_result(
            pin_path=args.pin,
            pin_ok=bool(args.pin_ok),
            backend_junit=args.backend_junit,
            frontend_json=args.frontend_json,
            infra_junit=args.infra_junit,
            mode=args.mode,
            scope=args.scope,
            extra_junits=extra_junits,
            extra_vitests=extra_vitests,
            extra_playwrights=extra_playwrights,
            stages=stages,
        )
        emit_gate_result(report, args.out)
    except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
        print(f"[gate-result] FAIL: {exc}", file=sys.stderr)
        return 1

    summary = report["summary"]
    verdict = "PASS" if report["ok"] else "FAIL"
    print(
        f"[gate-result] {verdict} -> {args.out} "
        f"(mode={report['mode']} total={summary['total']} passed={summary['passed']} "
        f"failed={summary['failed']} skipped={summary['skipped']} "
        f"requireNoSkip={str(report['requireNoSkip']).lower()})"
    )
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
