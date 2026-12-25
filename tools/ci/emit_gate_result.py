from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from tools.ci.check_zero_skips import ParsedReport, parse_junit, parse_vitest_json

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


def build_gate_result(
    *,
    pin_path: Path,
    pin_ok: bool,
    backend_junit: Path,
    frontend_json: Path,
    infra_junit: Path,
    mode: str = "ci",
    scope: str = "SV-Agent",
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

    suites = [pin_suite, backend_suite, frontend_suite, infra_suite]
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
    parser.add_argument("--mode", default="ci", choices=("ci", "local"))
    parser.add_argument("--scope", default="SV-Agent")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)

    try:
        report = build_gate_result(
            pin_path=args.pin,
            pin_ok=bool(args.pin_ok),
            backend_junit=args.backend_junit,
            frontend_json=args.frontend_json,
            infra_junit=args.infra_junit,
            mode=args.mode,
            scope=args.scope,
        )
        emit_gate_result(report, args.out)
    except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
        print(f"[gate-result] FAIL: {exc}", file=sys.stderr)
        return 1

    summary = report["summary"]
    verdict = "PASS" if report["ok"] else "FAIL"
    print(
        f"[gate-result] {verdict} -> {args.out} "
        f"(total={summary['total']} passed={summary['passed']} "
        f"failed={summary['failed']} skipped={summary['skipped']} "
        f"requireNoSkip={str(report['requireNoSkip']).lower()})"
    )
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
