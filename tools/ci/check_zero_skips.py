from __future__ import annotations

import argparse
import json
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).parents[2]
DEFAULT_ALLOWLIST = REPO_ROOT / "tools" / "ci" / "allowed_skips.json"


@dataclass(frozen=True)
class SkippedCase:
    id: str
    reason: str


@dataclass(frozen=True)
class ParsedReport:
    passed: list[str]
    failed: list[str]
    skipped: list[SkippedCase]
    header_errors: list[str]


def _normalize_path(raw: str) -> str:
    if not raw:
        return ""
    path = Path(raw)
    try:
        return path.resolve().relative_to(REPO_ROOT.resolve()).as_posix()
    except ValueError:
        normalized = raw.replace("\\", "/")
        for marker in ("apps/web/", "apps/api/", "tools/"):
            idx = normalized.find(marker)
            if idx != -1:
                return normalized[idx:]
        return path.name


def load_allowlist(allowlist_path: Path, suite: str) -> dict[str, str]:
    if not allowlist_path.is_file():
        raise ValueError(f"Allowlist file not found: {allowlist_path}")
    data = json.loads(allowlist_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise TypeError("Allowlist JSON root must be an object")
    suites = data.get("suites")
    if not isinstance(suites, dict):
        raise TypeError("Allowlist JSON must contain an object 'suites'")
    entries = suites.get(suite)
    if not isinstance(entries, list):
        raise TypeError(f"Allowlist suites[{suite!r}] must be a list")

    allowed: dict[str, str] = {}
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise TypeError(f"Allowlist suites[{suite!r}][{index}] must be an object")
        raw_id = entry.get("id")
        raw_reason = entry.get("reason")
        if not isinstance(raw_id, str) or not raw_id.strip():
            raise ValueError(
                f"Allowlist suites[{suite!r}][{index}] missing non-empty 'id'"
            )
        if not isinstance(raw_reason, str) or not raw_reason.strip():
            raise ValueError(
                f"Allowlist suites[{suite!r}][{index}] ({raw_id!r}) missing non-empty 'reason'"
            )
        allowed[raw_id.strip()] = raw_reason.strip()
    return allowed


def _parse_int_attr(element: ET.Element, name: str) -> int:
    raw = element.attrib.get(name)
    if raw is None or raw == "":
        return 0
    return int(raw)


def parse_junit(report_path: Path) -> ParsedReport:
    tree = ET.parse(report_path)
    root = tree.getroot()

    suites: list[ET.Element]
    if root.tag == "testsuites":
        suites = list(root.findall("testsuite"))
    elif root.tag == "testsuite":
        suites = [root]
    else:
        raise ValueError(f"Unexpected JUnit XML root tag: {root.tag!r}")

    passed: list[str] = []
    failed: list[str] = []
    skipped: list[SkippedCase] = []
    header_errors: list[str] = []
    header_skipped_total = 0
    header_failures_total = 0
    header_errors_total = 0

    for suite in suites:
        header_skipped_total += _parse_int_attr(suite, "skipped")
        header_failures_total += _parse_int_attr(suite, "failures")
        header_errors_total += _parse_int_attr(suite, "errors")
        for case in suite.findall(".//testcase"):
            classname = case.attrib.get("classname", "").strip()
            name = case.attrib.get("name", "").strip()
            case_id = f"{classname}::{name}" if classname else name
            failure_el = case.find("failure")
            error_el = case.find("error")
            skipped_el = case.find("skipped")
            if failure_el is not None or error_el is not None:
                failed.append(case_id)
            elif skipped_el is not None:
                reason = (
                    skipped_el.attrib.get("message") or (skipped_el.text or "")
                ).strip() or "(no reason provided)"
                skipped.append(SkippedCase(id=case_id, reason=reason))
            else:
                passed.append(case_id)

    if header_skipped_total > len(skipped):
        header_errors.append(
            f"JUnit header reports skipped={header_skipped_total} "
            f"but only {len(skipped)} <skipped> testcase(s) were parsed"
        )
    if header_failures_total + header_errors_total > len(failed):
        header_errors.append(
            f"JUnit header reports failures+errors={header_failures_total + header_errors_total} "
            f"but only {len(failed)} failed testcase(s) were parsed"
        )

    return ParsedReport(
        passed=passed,
        failed=failed,
        skipped=skipped,
        header_errors=header_errors,
    )


def parse_vitest_json(report_path: Path) -> ParsedReport:
    data = json.loads(report_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise TypeError("Vitest JSON root must be an object")

    test_results = data.get("testResults")
    if not isinstance(test_results, list):
        raise TypeError("Vitest JSON missing list 'testResults'")

    passed: list[str] = []
    failed: list[str] = []
    skipped: list[SkippedCase] = []
    header_errors: list[str] = []

    for suite in test_results:
        if not isinstance(suite, dict):
            header_errors.append("Malformed suite entry in Vitest testResults")
            continue
        file_label = _normalize_path(str(suite.get("name", "")))
        assertions = suite.get("assertionResults")
        if not isinstance(assertions, list):
            if suite.get("status") == "failed":
                failed.append(file_label or "<unknown-suite>")
            continue
        for item in assertions:
            if not isinstance(item, dict):
                failed.append(f"{file_label}::<malformed>")
                continue
            full_name = str(item.get("fullName") or item.get("title") or "").strip()
            case_id = f"{file_label}::{full_name}" if file_label else full_name
            status = item.get("status")
            if status == "passed":
                passed.append(case_id)
            elif status in {"skipped", "pending", "todo"}:
                skipped.append(
                    SkippedCase(id=case_id, reason=f"vitest status={status}")
                )
            else:
                failed.append(case_id)

    num_pending = int(data.get("numPendingTests") or 0)
    num_todo = int(data.get("numTodoTests") or 0)
    header_skipped = num_pending + num_todo
    if header_skipped > len(skipped):
        header_errors.append(
            f"Vitest summary reports pending+todo={header_skipped} "
            f"but only {len(skipped)} skipped assertion(s) were parsed"
        )

    num_failed = int(data.get("numFailedTests") or 0)
    if num_failed > len(failed):
        header_errors.append(
            f"Vitest summary reports numFailedTests={num_failed} "
            f"but only {len(failed)} failed assertion(s) were parsed"
        )

    if data.get("success") is False and not failed and not header_errors:
        header_errors.append("Vitest summary reports success=false")

    return ParsedReport(
        passed=passed,
        failed=failed,
        skipped=skipped,
        header_errors=header_errors,
    )


def _walk_playwright_suites(
    suites: list[dict[str, Any]],
    parent_titles: tuple[str, ...],
    passed: list[str],
    failed: list[str],
    skipped: list[SkippedCase],
) -> None:
    for suite in suites:
        title = str(suite.get("title") or "").strip()
        next_titles = (*parent_titles, title) if title else parent_titles
        file_label = _normalize_path(str(suite.get("file") or ""))
        for spec in suite.get("specs") or []:
            spec_title = str(spec.get("title") or "").strip()
            spec_file = _normalize_path(str(spec.get("file") or "")) or file_label
            title_parts = [part for part in (*next_titles, spec_title) if part]
            base_id = " > ".join(title_parts)
            if spec_file and not base_id.startswith(spec_file):
                base_id = f"{spec_file} > {base_id}"
            tests = spec.get("tests") or []
            for test in tests:
                project_name = str(test.get("projectName") or "").strip()
                case_id = f"[{project_name}] {base_id}" if project_name else base_id
                status = str(test.get("status") or "").strip()
                results = test.get("results") or []
                result_statuses = [str(r.get("status") or "").strip() for r in results]
                if status == "skipped" or (
                    result_statuses and all(st == "skipped" for st in result_statuses)
                ):
                    skipped.append(
                        SkippedCase(
                            id=case_id,
                            reason=f"playwright status={status or 'skipped'}",
                        )
                    )
                elif status in {"expected", "flaky"}:
                    passed.append(case_id)
                else:
                    failed.append(case_id)
        child_suites = suite.get("suites") or []
        if child_suites:
            _walk_playwright_suites(child_suites, next_titles, passed, failed, skipped)


def parse_playwright_json(report_path: Path) -> ParsedReport:
    data = json.loads(report_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise TypeError("Playwright JSON root must be an object")

    suites = data.get("suites")
    if not isinstance(suites, list):
        raise TypeError("Playwright JSON missing list 'suites'")

    passed: list[str] = []
    failed: list[str] = []
    skipped: list[SkippedCase] = []
    header_errors: list[str] = []
    _walk_playwright_suites(suites, (), passed, failed, skipped)

    stats = data.get("stats") or {}
    if isinstance(stats, dict):
        stats_skipped = int(stats.get("skipped") or 0)
        stats_unexpected = int(stats.get("unexpected") or 0)
        if stats_skipped > len(skipped):
            header_errors.append(
                f"Playwright stats reports skipped={stats_skipped} "
                f"but only {len(skipped)} skipped test(s) were parsed"
            )
        if stats_unexpected > len(failed):
            header_errors.append(
                f"Playwright stats reports unexpected={stats_unexpected} "
                f"but only {len(failed)} failed test(s) were parsed"
            )

    errors = data.get("errors") or []
    if errors:
        header_errors.append(
            f"Playwright report contains {len(errors)} top-level error(s)"
        )

    return ParsedReport(
        passed=passed,
        failed=failed,
        skipped=skipped,
        header_errors=header_errors,
    )


def _matches_required(case_id: str, required: str) -> bool:
    return (
        case_id == required or case_id.endswith(f"::{required}") or required in case_id
    )


def _append_summary(
    summary_file: Path,
    *,
    suite: str,
    total: int,
    passed: int,
    failed: int,
    skipped: int,
    allowed_skipped: int,
    unexpected_skipped: int,
    verdict: str,
    required_hits: list[str],
) -> None:
    lines = [
        f"### Zero-skip gate · `{suite}` — **{verdict}**",
        "",
        "| Suite | Total | Passed | Failed | Skipped | Allowed Skipped | Unexpected Skipped |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        f"| `{suite}` | {total} | {passed} | {failed} | {skipped} | {allowed_skipped} | {unexpected_skipped} |",
        "",
    ]
    if required_hits:
        lines.append("Executed & passed required tests:")
        for hit in required_hits:
            lines.append(f"- `{hit}`")
        lines.append("")
    with summary_file.open("a", encoding="utf-8") as handle:
        handle.write("\n".join(lines))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Fail CI if any test is skipped outside the explicit allowlist."
    )
    parser.add_argument(
        "--suite",
        required=True,
        choices=(
            "backend",
            "frontend",
            "e2e",
            "contracts-backend",
            "contracts-frontend",
            "contracts-infra",
            "load-tools",
        ),
    )
    parser.add_argument(
        "--format",
        required=True,
        dest="report_format",
        choices=("junit", "vitest-json", "playwright-json"),
    )
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--allowlist", type=Path, default=DEFAULT_ALLOWLIST)
    parser.add_argument(
        "--require-executed",
        action="append",
        default=[],
        help="Test name/substring that must appear as passed (repeatable).",
    )
    parser.add_argument("--summary-file", type=Path, default=None)
    args = parser.parse_args(argv)

    try:
        allowed_map = load_allowlist(args.allowlist, args.suite)
    except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
        print(f"[zero-skip-gate] FAIL invalid allowlist: {exc}", file=sys.stderr)
        return 1

    if not args.report.is_file():
        print(
            f"[zero-skip-gate] FAIL report file not found: {args.report}",
            file=sys.stderr,
        )
        return 1

    try:
        if args.report_format == "junit":
            report = parse_junit(args.report)
        elif args.report_format == "vitest-json":
            report = parse_vitest_json(args.report)
        else:
            report = parse_playwright_json(args.report)
    except (OSError, ET.ParseError, json.JSONDecodeError, TypeError, ValueError) as exc:
        print(f"[zero-skip-gate] FAIL unable to parse report: {exc}", file=sys.stderr)
        return 1

    total = len(report.passed) + len(report.failed) + len(report.skipped)
    allowed_skips = [case for case in report.skipped if case.id in allowed_map]
    unexpected_skips = [case for case in report.skipped if case.id not in allowed_map]

    required_hits: list[str] = []
    missing_required: list[str] = []
    for req in args.require_executed:
        matched = next(
            (case_id for case_id in report.passed if _matches_required(case_id, req)),
            None,
        )
        if matched is None:
            missing_required.append(req)
        else:
            required_hits.append(matched)

    failed_gate = (
        total == 0
        or len(report.failed) > 0
        or len(unexpected_skips) > 0
        or len(report.header_errors) > 0
        or len(missing_required) > 0
    )
    verdict = "FAIL" if failed_gate else "PASS"

    print(
        f"[zero-skip-gate] suite={args.suite} total={total} passed={len(report.passed)} "
        f"failed={len(report.failed)} skipped={len(report.skipped)} "
        f"allowed_skipped={len(allowed_skips)} unexpected_skipped={len(unexpected_skips)} "
        f"result={verdict}"
    )

    for case in allowed_skips:
        print(f"ALLOWED SKIP: {case.id} — {allowed_map[case.id]}")
    for hit in required_hits:
        print(f"EXECUTED & PASSED: {hit}")

    if args.summary_file is not None:
        _append_summary(
            args.summary_file,
            suite=args.suite,
            total=total,
            passed=len(report.passed),
            failed=len(report.failed),
            skipped=len(report.skipped),
            allowed_skipped=len(allowed_skips),
            unexpected_skipped=len(unexpected_skips),
            verdict=verdict,
            required_hits=required_hits,
        )

    if total == 0:
        print("[zero-skip-gate] FAIL: report contains 0 tests", file=sys.stderr)
    for err in report.header_errors:
        print(f"[zero-skip-gate] FAIL header check: {err}", file=sys.stderr)
    for case_id in report.failed:
        print(f"FAILED: {case_id}", file=sys.stderr)
    for case in unexpected_skips:
        print(f"UNEXPECTED SKIP: {case.id} ({case.reason})", file=sys.stderr)
    for req in missing_required:
        print(f"REQUIRED TEST NOT PASSED: {req}", file=sys.stderr)

    return 1 if failed_gate else 0


if __name__ == "__main__":
    raise SystemExit(main())
