from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

from tests.contracts.loader import PIN_PATH, REPO_ROOT, get_soul_contracts_root

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.ci.emit_gate_result import build_gate_result, emit_gate_result


def test_gate_result_passes_soul_evidence_bundle_and_sync_checks(tmp_path: Path) -> None:
    backend_junit = tmp_path / "backend.xml"
    backend_junit.write_text(
        '<testsuite tests="2" failures="0" errors="0" skipped="0">'
        '<testcase classname="tests.contracts.test_a" name="test_one" />'
        '<testcase classname="tests.contracts.test_a" name="test_two" />'
        "</testsuite>",
        encoding="utf-8",
    )
    frontend_json = tmp_path / "frontend.json"
    frontend_json.write_text(
        json.dumps(
            {
                "success": True,
                "numFailedTests": 0,
                "numPendingTests": 0,
                "numTodoTests": 0,
                "testResults": [
                    {
                        "name": "src/contracts/__tests__/contracts-pin.test.ts",
                        "assertionResults": [
                            {"fullName": "contracts pin loads", "status": "passed"}
                        ],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    infra_junit = tmp_path / "infra.xml"
    infra_junit.write_text(
        '<testsuite tests="1" failures="0" errors="0" skipped="0">'
        '<testcase classname="infra.tests.test_ingress" name="test_schema" />'
        "</testsuite>",
        encoding="utf-8",
    )

    report = build_gate_result(
        pin_path=PIN_PATH,
        pin_ok=True,
        backend_junit=backend_junit,
        frontend_json=frontend_json,
        infra_junit=infra_junit,
        mode="ci",
        scope="SV-Agent",
    )
    gate_path = tmp_path / "gate-result.json"
    emit_gate_result(report, gate_path)

    loaded = json.loads(gate_path.read_text(encoding="utf-8"))
    # Parity assertions matching Soul scripts/check-evidence-sync.mjs:L295-L307
    assert loaded["schema_version"] == "sv-agent-gate-result-v1"
    assert loaded["ok"] is True
    assert loaded["requireNoSkip"] is True
    assert loaded["summary"]["skipped"] == 0
    assert loaded["summary"]["failed"] == 0
    assert loaded["summary"]["passed"] == loaded["summary"]["total"] == 5

    # Real ingestion via Soul scripts/generate-evidence-bundle.mjs
    soul_root = get_soul_contracts_root()
    node = shutil.which("node")
    assert node is not None, "node is required to execute Soul's generate-evidence-bundle.mjs"
    bundle_script = soul_root / "scripts" / "generate-evidence-bundle.mjs"
    assert bundle_script.is_file(), f"Missing {bundle_script}"
    bundle_out = tmp_path / "evidence-bundle.json"
    proc = subprocess.run(
        [
            node,
            str(bundle_script),
            "--repo",
            "SV-Agent",
            "--wave",
            "R-Wave-1",
            "--repo-dir",
            str(REPO_ROOT),
            "--gate-report",
            str(gate_path),
            "--skipped-contracts",
            "0",
            "--out",
            str(bundle_out),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    bundle = json.loads(bundle_out.read_text(encoding="utf-8"))
    assert bundle["schema_version"] == "sage-evidence-bundle-v1"
    assert bundle["contract_epoch"] == loaded["contract_epoch"]
    assert bundle["soul_pin_sha256"] == loaded["soul_pin_sha256"]
    assert bundle["skipped_contract_tests"] == 0
    assert bundle["gate_summary"]["ok"] is True
    assert bundle["gate_summary"]["require_no_skip"] is True
    assert bundle["gate_summary"]["summary"] == loaded["summary"]
