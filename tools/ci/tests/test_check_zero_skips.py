from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from tools.ci.check_zero_skips import main


def _write_allowlist(path: Path, suite: str, entries: list[dict[str, str]]) -> Path:
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "suites": {"backend": [], "frontend": [], "e2e": [], suite: entries},
            }
        ),
        encoding="utf-8",
    )
    return path


def _run(argv: list[str]) -> tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


class CheckZeroSkipsTests(unittest.TestCase):
    def test_junit_clean_report_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            allow = _write_allowlist(root / "allow.json", "backend", [])
            report = root / "junit.xml"
            report.write_text(
                '<testsuite tests="2" failures="0" errors="0" skipped="0">'
                '<testcase classname="tests.unit.test_a" name="test_one" />'
                '<testcase classname="tests.unit.test_a" name="test_two" />'
                "</testsuite>",
                encoding="utf-8",
            )
            code, out, err = _run(
                [
                    "--suite",
                    "backend",
                    "--format",
                    "junit",
                    "--report",
                    str(report),
                    "--allowlist",
                    str(allow),
                    "--require-executed",
                    "test_two",
                ]
            )
            self.assertEqual(code, 0, err)
            self.assertIn("total=2 passed=2 failed=0 skipped=0", out)
            self.assertIn("EXECUTED & PASSED: tests.unit.test_a::test_two", out)

    def test_junit_unexpected_skip_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            allow = _write_allowlist(root / "allow.json", "backend", [])
            report = root / "junit.xml"
            report.write_text(
                '<testsuite tests="2" failures="0" errors="0" skipped="1">'
                '<testcase classname="tests.unit.test_a" name="test_ok" />'
                '<testcase classname="tests.unit.test_a" name="test_skipped">'
                '<skipped message="missing ffmpeg" />'
                "</testcase>"
                "</testsuite>",
                encoding="utf-8",
            )
            code, out, err = _run(
                [
                    "--suite",
                    "backend",
                    "--format",
                    "junit",
                    "--report",
                    str(report),
                    "--allowlist",
                    str(allow),
                ]
            )
            self.assertEqual(code, 1)
            self.assertIn("unexpected_skipped=1", out)
            self.assertIn("UNEXPECTED SKIP: tests.unit.test_a::test_skipped", err)

    def test_junit_xfail_counts_as_skip_and_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            allow = _write_allowlist(root / "allow.json", "backend", [])
            report = root / "junit.xml"
            report.write_text(
                '<testsuite tests="1" failures="0" errors="0" skipped="1">'
                '<testcase classname="tests.unit.test_a" name="test_expected_fail">'
                '<skipped type="pytest.xfail" message="known bug" />'
                "</testcase>"
                "</testsuite>",
                encoding="utf-8",
            )
            code, _, err = _run(
                [
                    "--suite",
                    "backend",
                    "--format",
                    "junit",
                    "--report",
                    str(report),
                    "--allowlist",
                    str(allow),
                ]
            )
            self.assertEqual(code, 1)
            self.assertIn("test_expected_fail", err)

    def test_junit_header_skip_mismatch_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            allow = _write_allowlist(root / "allow.json", "backend", [])
            report = root / "junit.xml"
            report.write_text(
                '<testsuite tests="2" failures="0" errors="0" skipped="1">'
                '<testcase classname="tests.unit.test_a" name="test_ok" />'
                "</testsuite>",
                encoding="utf-8",
            )
            code, _, err = _run(
                [
                    "--suite",
                    "backend",
                    "--format",
                    "junit",
                    "--report",
                    str(report),
                    "--allowlist",
                    str(allow),
                ]
            )
            self.assertEqual(code, 1)
            self.assertIn("header check", err)

    def test_allowlisted_skip_with_reason_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            allow = _write_allowlist(
                root / "allow.json",
                "backend",
                [
                    {
                        "id": "tests.unit.test_a::test_known",
                        "reason": "External fixture unavailable",
                    }
                ],
            )
            report = root / "junit.xml"
            report.write_text(
                '<testsuite tests="2" failures="0" errors="0" skipped="1">'
                '<testcase classname="tests.unit.test_a" name="test_ok" />'
                '<testcase classname="tests.unit.test_a" name="test_known">'
                '<skipped message="External fixture unavailable" />'
                "</testcase>"
                "</testsuite>",
                encoding="utf-8",
            )
            code, out, err = _run(
                [
                    "--suite",
                    "backend",
                    "--format",
                    "junit",
                    "--report",
                    str(report),
                    "--allowlist",
                    str(allow),
                ]
            )
            self.assertEqual(code, 0, err)
            self.assertIn("allowed_skipped=1 unexpected_skipped=0", out)
            self.assertIn("ALLOWED SKIP: tests.unit.test_a::test_known", out)

    def test_allowlist_entry_without_reason_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            allow = _write_allowlist(
                root / "allow.json",
                "backend",
                [{"id": "tests.unit.test_a::test_known", "reason": "   "}],
            )
            report = root / "junit.xml"
            report.write_text(
                '<testsuite tests="1" failures="0" errors="0" skipped="0">'
                '<testcase classname="tests.unit.test_a" name="test_ok" />'
                "</testsuite>",
                encoding="utf-8",
            )
            code, _, err = _run(
                [
                    "--suite",
                    "backend",
                    "--format",
                    "junit",
                    "--report",
                    str(report),
                    "--allowlist",
                    str(allow),
                ]
            )
            self.assertEqual(code, 1)
            self.assertIn("missing non-empty 'reason'", err)

    def test_empty_report_and_failed_test_fail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            allow = _write_allowlist(root / "allow.json", "backend", [])
            empty_report = root / "empty.xml"
            empty_report.write_text(
                '<testsuite tests="0" failures="0" errors="0" skipped="0" />',
                encoding="utf-8",
            )
            code_empty, _, err_empty = _run(
                [
                    "--suite",
                    "backend",
                    "--format",
                    "junit",
                    "--report",
                    str(empty_report),
                    "--allowlist",
                    str(allow),
                ]
            )
            self.assertEqual(code_empty, 1)
            self.assertIn("0 tests", err_empty)

            fail_report = root / "fail.xml"
            fail_report.write_text(
                '<testsuite tests="1" failures="1" errors="0" skipped="0">'
                '<testcase classname="tests.unit.test_a" name="test_boom">'
                '<failure message="boom" />'
                "</testcase>"
                "</testsuite>",
                encoding="utf-8",
            )
            code_fail, _, err_fail = _run(
                [
                    "--suite",
                    "backend",
                    "--format",
                    "junit",
                    "--report",
                    str(fail_report),
                    "--allowlist",
                    str(allow),
                ]
            )
            self.assertEqual(code_fail, 1)
            self.assertIn("FAILED: tests.unit.test_a::test_boom", err_fail)

    def test_require_executed_missing_or_skipped_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            allow = _write_allowlist(
                root / "allow.json",
                "backend",
                [{"id": "tests.unit.test_a::test_ffmpeg", "reason": "temp"}],
            )
            report = root / "junit.xml"
            report.write_text(
                '<testsuite tests="2" failures="0" errors="0" skipped="1">'
                '<testcase classname="tests.unit.test_a" name="test_ok" />'
                '<testcase classname="tests.unit.test_a" name="test_ffmpeg">'
                '<skipped message="no ffmpeg" />'
                "</testcase>"
                "</testsuite>",
                encoding="utf-8",
            )
            code, _, err = _run(
                [
                    "--suite",
                    "backend",
                    "--format",
                    "junit",
                    "--report",
                    str(report),
                    "--allowlist",
                    str(allow),
                    "--require-executed",
                    "test_ffmpeg",
                ]
            )
            self.assertEqual(code, 1)
            self.assertIn("REQUIRED TEST NOT PASSED: test_ffmpeg", err)

    def test_vitest_json_clean_passes_and_skip_pending_todo_fail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            allow = _write_allowlist(root / "allow.json", "frontend", [])
            clean = root / "clean.json"
            clean.write_text(
                json.dumps(
                    {
                        "success": True,
                        "numFailedTests": 0,
                        "numPendingTests": 0,
                        "numTodoTests": 0,
                        "testResults": [
                            {
                                "name": "/workspace/apps/web/src/routes/__tests__/a.test.tsx",
                                "assertionResults": [
                                    {"fullName": "suite renders", "status": "passed"}
                                ],
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            code_ok, out_ok, err_ok = _run(
                [
                    "--suite",
                    "frontend",
                    "--format",
                    "vitest-json",
                    "--report",
                    str(clean),
                    "--allowlist",
                    str(allow),
                ]
            )
            self.assertEqual(code_ok, 0, err_ok)
            self.assertIn("passed=1 failed=0 skipped=0", out_ok)

            for status in ("skipped", "pending", "todo"):
                with self.subTest(status=status):
                    bad = root / f"{status}.json"
                    bad.write_text(
                        json.dumps(
                            {
                                "success": True,
                                "numFailedTests": 0,
                                "numPendingTests": 1 if status != "todo" else 0,
                                "numTodoTests": 1 if status == "todo" else 0,
                                "testResults": [
                                    {
                                        "name": "/workspace/apps/web/src/routes/__tests__/a.test.tsx",
                                        "assertionResults": [
                                            {
                                                "fullName": f"suite {status}",
                                                "status": status,
                                            }
                                        ],
                                    }
                                ],
                            }
                        ),
                        encoding="utf-8",
                    )
                    code_bad, _, err_bad = _run(
                        [
                            "--suite",
                            "frontend",
                            "--format",
                            "vitest-json",
                            "--report",
                            str(bad),
                            "--allowlist",
                            str(allow),
                        ]
                    )
                    self.assertEqual(code_bad, 1)
                    self.assertIn("UNEXPECTED SKIP:", err_bad)

    def test_playwright_json_clean_passes_and_skip_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            allow = _write_allowlist(root / "allow.json", "e2e", [])
            clean = root / "pw-clean.json"
            clean.write_text(
                json.dumps(
                    {
                        "stats": {
                            "expected": 1,
                            "unexpected": 0,
                            "skipped": 0,
                            "flaky": 0,
                        },
                        "errors": [],
                        "suites": [
                            {
                                "title": "p0-success.spec.ts",
                                "file": "p0-success.spec.ts",
                                "specs": [
                                    {
                                        "title": "runs flow",
                                        "file": "p0-success.spec.ts",
                                        "tests": [
                                            {
                                                "projectName": "chromium",
                                                "status": "expected",
                                                "results": [{"status": "passed"}],
                                            }
                                        ],
                                    }
                                ],
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            code_ok, out_ok, err_ok = _run(
                [
                    "--suite",
                    "e2e",
                    "--format",
                    "playwright-json",
                    "--report",
                    str(clean),
                    "--allowlist",
                    str(allow),
                ]
            )
            self.assertEqual(code_ok, 0, err_ok)
            self.assertIn("passed=1 failed=0 skipped=0", out_ok)

            skipped_report = root / "pw-skip.json"
            skipped_report.write_text(
                json.dumps(
                    {
                        "stats": {
                            "expected": 0,
                            "unexpected": 0,
                            "skipped": 1,
                            "flaky": 0,
                        },
                        "errors": [],
                        "suites": [
                            {
                                "title": "p0-success.spec.ts",
                                "file": "p0-success.spec.ts",
                                "specs": [
                                    {
                                        "title": "skipped flow",
                                        "file": "p0-success.spec.ts",
                                        "tests": [
                                            {
                                                "projectName": "chromium",
                                                "status": "skipped",
                                                "results": [{"status": "skipped"}],
                                            }
                                        ],
                                    }
                                ],
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            code_bad, _, err_bad = _run(
                [
                    "--suite",
                    "e2e",
                    "--format",
                    "playwright-json",
                    "--report",
                    str(skipped_report),
                    "--allowlist",
                    str(allow),
                ]
            )
            self.assertEqual(code_bad, 1)
            self.assertIn("UNEXPECTED SKIP:", err_bad)


if __name__ == "__main__":
    unittest.main()
