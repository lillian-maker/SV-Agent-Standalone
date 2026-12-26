from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import Any

from tools.ci.check_acceptance_ledger import (
    DEFAULT_LEDGER_TEMPLATE,
    DEFAULT_ROSTER_TEMPLATE,
    validate_strict,
    validate_templates,
)

EXPECTED_SHA = "a" * 64


def _soul_root() -> Path:
    raw = os.environ.get("SOUL_CONTRACTS_ROOT", "").strip()
    if not raw:
        raise RuntimeError(
            "SOUL_CONTRACTS_ROOT must be set to Sage-Native-soul checkout (fail-closed)."
        )
    return Path(raw)


def _valid_ledger() -> dict[str, Any]:
    return {
        "schema_version": "sage-acceptance-ledger-v1",
        "wave": "R-Wave-3",
        "updated_at": "2026-12-26",
        "environment_freeze_ref": "ci-main-full-run-1",
        "dataset_ref": "synthetic-e2e-fixtures-v1",
        "skipped_contract_tests": 0,
        "independent_verifier_id": "person:alice-verifier",
        "scenarios": [
            {
                "scenario_id": "S01",
                "title": "S1-S5 synthetic video flow acceptance",
                "status": "human_signed_off",
                "capability_ids": ["D01-01"],
                "evidence_refs": ["ci:run-123"],
                "hard_gates_passed": True,
                "human_signoff": {
                    "signed": True,
                    "verifier_id": "person:alice-verifier",
                    "signed_at": "2026-12-26T10:00:00Z",
                },
            }
        ],
    }


def _role(role: str, signer: str, sha: str = EXPECTED_SHA) -> dict[str, Any]:
    return {
        "role": role,
        "signer": signer,
        "authority_basis": "D-77 wave roster",
        "subject_sha256": sha,
        "scope": "R-Wave-3",
        "signed_at": "2026-12-26T10:00:00Z",
        "conflict_declaration": "No conflict of interest",
        "evidence_refs": ["ci:run-123"],
        "session_id": f"session-{role}",
    }


def _valid_roster() -> dict[str, Any]:
    return {
        "schema_version": "sv-agent-signoff-roster-v1",
        "wave": "R-Wave-3",
        "subject_sha256": EXPECTED_SHA,
        "roles": {
            "maker": _role("maker", "person:bob-maker"),
            "sage_integrator": _role("sage_integrator", "person:bob-maker"),
            "independent_verifier": _role(
                "independent_verifier", "person:alice-verifier"
            ),
            "release_signer": _role("release_signer", "person:carol-release"),
        },
    }


class CheckAcceptanceLedgerTests(unittest.TestCase):
    def test_repo_templates_pass_template_check(self) -> None:
        errors = validate_templates(
            ledger_path=DEFAULT_LEDGER_TEMPLATE,
            roster_path=DEFAULT_ROSTER_TEMPLATE,
            soul_root=_soul_root(),
        )
        self.assertEqual(errors, [])

    def test_valid_signed_bundle_passes_strict_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = root / "ledger.json"
            roster = root / "roster.json"
            ledger.write_text(json.dumps(_valid_ledger()), encoding="utf-8")
            roster.write_text(json.dumps(_valid_roster()), encoding="utf-8")
            errors = validate_strict(
                ledger_path=ledger,
                roster_path=roster,
                expected_sha256=EXPECTED_SHA,
                soul_root=_soul_root(),
            )
            self.assertEqual(errors, [])

    def test_missing_role_fails_strict_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            roster_data = _valid_roster()
            del roster_data["roles"]["release_signer"]
            ledger = root / "ledger.json"
            roster = root / "roster.json"
            ledger.write_text(json.dumps(_valid_ledger()), encoding="utf-8")
            roster.write_text(json.dumps(roster_data), encoding="utf-8")
            errors = validate_strict(
                ledger_path=ledger,
                roster_path=roster,
                expected_sha256=EXPECTED_SHA,
                soul_root=_soul_root(),
            )
            self.assertTrue(any("release_signer" in e for e in errors), errors)

    def test_maker_same_as_independent_verifier_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            roster_data = _valid_roster()
            roster_data["roles"]["maker"]["signer"] = "person:alice-verifier"
            ledger = root / "ledger.json"
            roster = root / "roster.json"
            ledger.write_text(json.dumps(_valid_ledger()), encoding="utf-8")
            roster.write_text(json.dumps(roster_data), encoding="utf-8")
            errors = validate_strict(
                ledger_path=ledger,
                roster_path=roster,
                expected_sha256=EXPECTED_SHA,
                soul_root=_soul_root(),
            )
            self.assertTrue(
                any("maker and independent_verifier" in e for e in errors), errors
            )

    def test_subject_sha256_mismatch_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = root / "ledger.json"
            roster = root / "roster.json"
            ledger.write_text(json.dumps(_valid_ledger()), encoding="utf-8")
            roster.write_text(json.dumps(_valid_roster()), encoding="utf-8")
            errors = validate_strict(
                ledger_path=ledger,
                roster_path=roster,
                expected_sha256="b" * 64,
                soul_root=_soul_root(),
            )
            self.assertTrue(any("subject_sha256 mismatch" in e for e in errors), errors)

    def test_extra_field_in_ledger_fails_locked_schema(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bad = _valid_ledger()
            bad["maker"] = "person:bob-maker"
            ledger = root / "ledger.json"
            roster = root / "roster.json"
            ledger.write_text(json.dumps(bad), encoding="utf-8")
            roster.write_text(json.dumps(_valid_roster()), encoding="utf-8")
            errors = validate_strict(
                ledger_path=ledger,
                roster_path=roster,
                expected_sha256=EXPECTED_SHA,
                soul_root=_soul_root(),
            )
            self.assertTrue(any("Additional properties" in e for e in errors), errors)

    def test_template_with_fabricated_signer_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger_data = json.loads(
                DEFAULT_LEDGER_TEMPLATE.read_text(encoding="utf-8")
            )
            ledger_data["independent_verifier_id"] = "person:placeholder"
            ledger = root / "ledger.json"
            ledger.write_text(json.dumps(ledger_data), encoding="utf-8")
            errors = validate_templates(
                ledger_path=ledger,
                roster_path=DEFAULT_ROSTER_TEMPLATE,
                soul_root=_soul_root(),
            )
            self.assertTrue(any("must remain null" in e for e in errors), errors)


if __name__ == "__main__":
    unittest.main()
