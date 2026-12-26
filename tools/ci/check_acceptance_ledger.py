from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator  # type: ignore[import-untyped]

REPO_ROOT = Path(__file__).parents[2]
DEFAULT_LEDGER_TEMPLATE = (
    REPO_ROOT / "docs" / "governance" / "acceptance" / "acceptance-ledger.template.json"
)
DEFAULT_ROSTER_TEMPLATE = (
    REPO_ROOT / "docs" / "governance" / "acceptance" / "signoff-roster.template.json"
)
REQUIRED_ROLES = (
    "maker",
    "sage_integrator",
    "independent_verifier",
    "release_signer",
)
PERSON_ID_RE = re.compile(r"^person:[a-z0-9-]+$")
SHA_RE = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$", re.IGNORECASE)
FORBIDDEN_SIGNER_TOKENS = (
    "tbd",
    "todo",
    "placeholder",
    "unassigned",
    "pending",
    "unknown",
    "fake",
    "dummy",
)
SCHEMA_REL_PATH = "docs/contracts/schemas/sage-acceptance-ledger-v1.schema.json"


def _resolve_soul_root(explicit: Path | None) -> Path:
    if explicit is not None:
        return explicit
    raw = os.environ.get("SOUL_CONTRACTS_ROOT", "").strip()
    if not raw:
        raise ValueError(
            "SOUL_CONTRACTS_ROOT is required (or pass --soul-root <path-to-Sage-Native-soul>)."
        )
    return Path(raw)


def _load_schema(soul_root: Path) -> dict[str, Any]:
    schema_path = soul_root / SCHEMA_REL_PATH
    if not schema_path.is_file():
        raise ValueError(f"Acceptance ledger schema not found: {schema_path}")
    data = json.loads(schema_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise TypeError(f"Schema root must be an object: {schema_path}")
    return data


def _load_json_object(path: Path, label: str) -> dict[str, Any]:
    if not path.is_file():
        raise ValueError(f"{label} not found: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise TypeError(f"{label} root must be a JSON object: {path}")
    return data


def _is_valid_person_id(value: Any) -> bool:
    if not isinstance(value, str) or not PERSON_ID_RE.fullmatch(value.strip()):
        return False
    slug = value.strip().split(":", 1)[1]
    return not any(tok in slug for tok in FORBIDDEN_SIGNER_TOKENS)


def _non_empty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def validate_templates(
    *,
    ledger_path: Path,
    roster_path: Path,
    soul_root: Path,
) -> list[str]:
    errors: list[str] = []
    schema = _load_schema(soul_root)
    ledger = _load_json_object(ledger_path, "Acceptance ledger template")
    roster = _load_json_object(roster_path, "Signoff roster template")

    allowed_top = set(schema.get("properties", {}).keys())
    required_top = set(schema.get("required", []))
    actual_top = set(ledger.keys())
    extra_top = actual_top - allowed_top
    missing_top = required_top - actual_top
    if extra_top:
        errors.append(f"Ledger template has disallowed extra keys: {sorted(extra_top)}")
    if missing_top:
        errors.append(f"Ledger template missing required keys: {sorted(missing_top)}")
    if ledger.get("schema_version") != "sage-acceptance-ledger-v1":
        errors.append(
            "Ledger template schema_version must be 'sage-acceptance-ledger-v1'"
        )
    if ledger.get("skipped_contract_tests") != 0:
        errors.append("Ledger template skipped_contract_tests must equal 0")
    if ledger.get("independent_verifier_id") is not None:
        errors.append(
            "Ledger template independent_verifier_id must remain null (do not fabricate signers)"
        )

    scenario_schema = schema.get("$defs", {}).get("ScenarioAcceptanceRecord", {})
    allowed_scenario = set(scenario_schema.get("properties", {}).keys())
    required_scenario = set(scenario_schema.get("required", []))
    signoff_schema = scenario_schema.get("properties", {}).get("human_signoff", {})
    allowed_signoff = set(signoff_schema.get("properties", {}).keys())
    required_signoff = set(signoff_schema.get("required", []))

    scenarios = ledger.get("scenarios")
    if not isinstance(scenarios, list) or not scenarios:
        errors.append("Ledger template must contain at least one scenario entry")
    else:
        for idx, item in enumerate(scenarios):
            if not isinstance(item, dict):
                errors.append(f"Ledger template scenarios[{idx}] must be an object")
                continue
            extra_sc = set(item.keys()) - allowed_scenario
            missing_sc = required_scenario - set(item.keys())
            if extra_sc:
                errors.append(
                    f"scenarios[{idx}] has disallowed extra keys: {sorted(extra_sc)}"
                )
            if missing_sc:
                errors.append(
                    f"scenarios[{idx}] missing required keys: {sorted(missing_sc)}"
                )
            signoff = item.get("human_signoff")
            if not isinstance(signoff, dict):
                errors.append(f"scenarios[{idx}].human_signoff must be an object")
                continue
            extra_so = set(signoff.keys()) - allowed_signoff
            missing_so = required_signoff - set(signoff.keys())
            if extra_so:
                errors.append(
                    f"scenarios[{idx}].human_signoff has disallowed extra keys: {sorted(extra_so)}"
                )
            if missing_so:
                errors.append(
                    f"scenarios[{idx}].human_signoff missing required keys: {sorted(missing_so)}"
                )
            if signoff.get("signed") is not False:
                errors.append(
                    f"scenarios[{idx}].human_signoff.signed must be false in template"
                )
            if signoff.get("verifier_id") is not None:
                errors.append(
                    f"scenarios[{idx}].human_signoff.verifier_id must remain null in template"
                )
            if signoff.get("signed_at") is not None:
                errors.append(
                    f"scenarios[{idx}].human_signoff.signed_at must remain null in template"
                )

    if roster.get("schema_version") != "sv-agent-signoff-roster-v1":
        errors.append(
            "Roster template schema_version must be 'sv-agent-signoff-roster-v1'"
        )
    if roster.get("subject_sha256") is not None:
        errors.append("Roster template subject_sha256 must remain null")
    roles = roster.get("roles")
    if not isinstance(roles, dict):
        errors.append("Roster template 'roles' must be an object")
    else:
        for role_name in REQUIRED_ROLES:
            entry = roles.get(role_name)
            if not isinstance(entry, dict):
                errors.append(f"Roster template missing role object: {role_name}")
                continue
            if entry.get("role") != role_name:
                errors.append(
                    f"Roster template roles.{role_name}.role must equal {role_name!r}"
                )
            if entry.get("signer") is not None:
                errors.append(
                    f"Roster template roles.{role_name}.signer must remain null (do not fabricate signers)"
                )
            if entry.get("signed_at") is not None:
                errors.append(
                    f"Roster template roles.{role_name}.signed_at must remain null"
                )
    return errors


def validate_strict(
    *,
    ledger_path: Path,
    roster_path: Path,
    expected_sha256: str,
    soul_root: Path,
) -> list[str]:
    errors: list[str] = []
    expected_norm = expected_sha256.strip().lower()
    if not SHA_RE.fullmatch(expected_norm):
        return [
            f"expected_sha256 must be a 40-hex commit SHA or 64-hex SHA-256 digest (got {expected_sha256!r})"
        ]

    schema = _load_schema(soul_root)
    ledger = _load_json_object(ledger_path, "Acceptance ledger")
    roster = _load_json_object(roster_path, "Signoff roster")

    validator = Draft202012Validator(schema)
    for err in sorted(validator.iter_errors(ledger), key=lambda e: list(e.path)):
        loc = ".".join(str(p) for p in err.path) or "<root>"
        errors.append(f"Schema validation error at {loc}: {err.message}")

    if ledger.get("skipped_contract_tests") != 0:
        errors.append("skipped_contract_tests must equal 0")

    verifier_id = ledger.get("independent_verifier_id")
    if not _is_valid_person_id(verifier_id):
        errors.append(
            f"Invalid or placeholder independent_verifier_id: {verifier_id!r}"
        )

    scenarios = ledger.get("scenarios")
    if isinstance(scenarios, list):
        for idx, item in enumerate(scenarios):
            if not isinstance(item, dict):
                continue
            if item.get("status") == "blocked":
                errors.append(
                    f"scenarios[{idx}] ({item.get('scenario_id')}) is blocked"
                )
            signoff = item.get("human_signoff")
            if isinstance(signoff, dict) and signoff.get("signed") is True:
                if not _is_valid_person_id(signoff.get("verifier_id")):
                    errors.append(
                        f"scenarios[{idx}].human_signoff.verifier_id is invalid or placeholder"
                    )
                if verifier_id and signoff.get("verifier_id") != verifier_id:
                    errors.append(
                        f"scenarios[{idx}].human_signoff.verifier_id must match top-level independent_verifier_id"
                    )
                if not _non_empty_str(signoff.get("signed_at")):
                    errors.append(
                        f"scenarios[{idx}].human_signoff.signed_at must be non-empty when signed=true"
                    )

    if roster.get("schema_version") != "sv-agent-signoff-roster-v1":
        errors.append("Roster schema_version must be 'sv-agent-signoff-roster-v1'")

    roster_sha = roster.get("subject_sha256")
    if not isinstance(roster_sha, str) or roster_sha.strip().lower() != expected_norm:
        errors.append(
            f"Roster subject_sha256 mismatch: expected {expected_norm!r}, got {roster_sha!r}"
        )

    roles = roster.get("roles")
    if not isinstance(roles, dict):
        errors.append("Roster missing 'roles' object")
        return errors

    role_signers: dict[str, str] = {}
    role_sessions: dict[str, str] = {}
    for role_name in REQUIRED_ROLES:
        entry = roles.get(role_name)
        if not isinstance(entry, dict):
            errors.append(f"Missing required role in roster: {role_name}")
            continue
        signer = entry.get("signer")
        if not _is_valid_person_id(signer):
            errors.append(
                f"Role {role_name!r} signer is missing, invalid, or placeholder: {signer!r}"
            )
        else:
            role_signers[role_name] = str(signer).strip()
        entry_sha = entry.get("subject_sha256")
        if not isinstance(entry_sha, str) or entry_sha.strip().lower() != expected_norm:
            errors.append(
                f"Role {role_name!r} subject_sha256 mismatch: expected {expected_norm!r}, got {entry_sha!r}"
            )
        for req_field in (
            "authority_basis",
            "scope",
            "signed_at",
            "conflict_declaration",
        ):
            if not _non_empty_str(entry.get(req_field)):
                errors.append(f"Role {role_name!r} missing non-empty {req_field!r}")
        ev_refs = entry.get("evidence_refs")
        if (
            not isinstance(ev_refs, list)
            or not ev_refs
            or not all(_non_empty_str(r) for r in ev_refs)
        ):
            errors.append(f"Role {role_name!r} must include non-empty evidence_refs")
        session_id = entry.get("session_id")
        if _non_empty_str(session_id):
            role_sessions[role_name] = str(session_id).strip()

    ind_signer = role_signers.get("independent_verifier")
    if ind_signer:
        if isinstance(verifier_id, str) and ind_signer != verifier_id.strip():
            errors.append(
                f"Roster independent_verifier ({ind_signer}) does not match ledger independent_verifier_id ({verifier_id})"
            )
        if role_signers.get("maker") == ind_signer:
            errors.append(
                f"Separation-of-duties violation: maker and independent_verifier cannot be the same person ({ind_signer})"
            )
        if role_signers.get("sage_integrator") == ind_signer:
            errors.append(
                f"Separation-of-duties violation: sage_integrator and independent_verifier cannot be the same person ({ind_signer})"
            )

    ind_session = role_sessions.get("independent_verifier")
    if ind_session:
        if role_sessions.get("maker") == ind_session:
            errors.append(
                "Separation-of-duties violation: maker and independent_verifier cannot share the same session_id"
            )
        if role_sessions.get("sage_integrator") == ind_session:
            errors.append(
                "Separation-of-duties violation: sage_integrator and independent_verifier cannot share the same session_id"
            )

    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate D-77 acceptance ledger and four-role signoff roster."
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check-template", action="store_true")
    mode.add_argument("--strict", action="store_true")
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER_TEMPLATE)
    parser.add_argument("--roster", type=Path, default=DEFAULT_ROSTER_TEMPLATE)
    parser.add_argument("--expected-sha256", default="")
    parser.add_argument("--soul-root", type=Path, default=None)
    args = parser.parse_args(argv)

    try:
        soul_root = _resolve_soul_root(args.soul_root)
        if args.check_template:
            errors = validate_templates(
                ledger_path=args.ledger,
                roster_path=args.roster,
                soul_root=soul_root,
            )
        else:
            if not args.expected_sha256.strip():
                raise ValueError("--expected-sha256 is required with --strict")
            errors = validate_strict(
                ledger_path=args.ledger,
                roster_path=args.roster,
                expected_sha256=args.expected_sha256,
                soul_root=soul_root,
            )
    except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
        print(f"[acceptance-ledger] FAIL: {exc}", file=sys.stderr)
        return 1

    if errors:
        for err in errors:
            print(f"[acceptance-ledger] FAIL: {err}", file=sys.stderr)
        return 1

    label = "template" if args.check_template else "strict"
    print(f"[acceptance-ledger] PASS mode={label} ledger={args.ledger}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
