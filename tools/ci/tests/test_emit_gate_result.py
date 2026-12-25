from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from tools.ci.emit_gate_result import main


def _write_inputs(
    root: Path,
    *,
    backend_skipped: int = 0,
) -> tuple[Path, Path, Path, Path]:
    pin = root / "contracts-pin.json"
    pin.write_text(
        json.dumps(
            {
                "contract_epoch": "1.4",
                "soul_commit": "0" * 40,
                "soul_pin_sha256": "a" * 64,
            }
        ),
        encoding="utf-8",
    )
    backend = root / "backend.xml"
    skipped_case = (
        '<testcase classname="t" name="t_skip"><skipped message="no root" /></testcase>'
        if backend_skipped
        else ""
    )
    backend.write_text(
        f'<testsuite tests="{1 + backend_skipped}" failures="0" errors="0" '
        f'skipped="{backend_skipped}">'
        '<testcase classname="t" name="t_ok" />'
        f"{skipped_case}"
        "</testsuite>",
        encoding="utf-8",
    )
    frontend = root / "frontend.json"
    frontend.write_text(
        json.dumps(
            {
                "success": True,
                "numFailedTests": 0,
                "numPendingTests": 0,
                "numTodoTests": 0,
                "testResults": [
                    {
                        "name": "src/contracts/__tests__/a.test.ts",
                        "assertionResults": [{"fullName": "ok", "status": "passed"}],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    infra = root / "infra.xml"
    infra.write_text(
        '<testsuite tests="1" failures="0" errors="0" skipped="0">'
        '<testcase classname="i" name="i_ok" />'
        "</testsuite>",
        encoding="utf-8",
    )
    return pin, backend, frontend, infra


class EmitGateResultTests(unittest.TestCase):
    def test_clean_run_emits_passing_gate_result(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pin, backend, frontend, infra = _write_inputs(root)
            out_path = root / "out" / "gate-result.json"
            stdout = io.StringIO()
            stderr = io.StringIO()
            with redirect_stdout(stdout), redirect_stderr(stderr):
                code = main(
                    [
                        "--pin",
                        str(pin),
                        "--pin-ok",
                        "--backend-junit",
                        str(backend),
                        "--frontend-json",
                        str(frontend),
                        "--infra-junit",
                        str(infra),
                        "--out",
                        str(out_path),
                    ]
                )
            self.assertEqual(code, 0, stderr.getvalue())
            data = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(data["schema_version"], "sv-agent-gate-result-v1")
            self.assertTrue(data["ok"])
            self.assertTrue(data["requireNoSkip"])
            self.assertEqual(data["contract_epoch"], "1.4")
            self.assertEqual(
                data["summary"], {"total": 4, "passed": 4, "failed": 0, "skipped": 0}
            )
            self.assertEqual(
                [s["name"] for s in data["suites"]],
                ["pin", "backend-contracts", "frontend-contracts", "infra-contracts"],
            )

    def test_skipped_test_marks_gate_result_failed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pin, backend, frontend, infra = _write_inputs(root, backend_skipped=1)
            out_path = root / "gate-result.json"
            stdout = io.StringIO()
            stderr = io.StringIO()
            with redirect_stdout(stdout), redirect_stderr(stderr):
                code = main(
                    [
                        "--pin",
                        str(pin),
                        "--pin-ok",
                        "--backend-junit",
                        str(backend),
                        "--frontend-json",
                        str(frontend),
                        "--infra-junit",
                        str(infra),
                        "--out",
                        str(out_path),
                    ]
                )
            self.assertEqual(code, 1)
            data = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertFalse(data["ok"])
            self.assertEqual(data["summary"]["skipped"], 1)

    def test_pin_failure_marks_gate_result_failed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pin, backend, frontend, infra = _write_inputs(root)
            out_path = root / "gate-result.json"
            stdout = io.StringIO()
            stderr = io.StringIO()
            with redirect_stdout(stdout), redirect_stderr(stderr):
                code = main(
                    [
                        "--pin",
                        str(pin),
                        "--pin-failed",
                        "--backend-junit",
                        str(backend),
                        "--frontend-json",
                        str(frontend),
                        "--infra-junit",
                        str(infra),
                        "--out",
                        str(out_path),
                    ]
                )
            self.assertEqual(code, 1)
            data = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertFalse(data["ok"])
            self.assertEqual(data["summary"]["failed"], 1)


if __name__ == "__main__":
    unittest.main()
