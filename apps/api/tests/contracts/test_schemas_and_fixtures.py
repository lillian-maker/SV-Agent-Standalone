from __future__ import annotations

import re
from typing import Any

import pytest

from tests.contracts.loader import (
    apply_fixture_mutations,
    build_validator,
    check_schema,
    list_pinned_contracts,
    load_contract_json,
    load_schema,
)

EXPECTED_SCHEMA_COUNT = 22
EXPECTED_SCHEMA_REF_COUNT = 16

DIRECT_SCHEMA_REF_FILES: tuple[str, ...] = (
    "docs/contracts/sage-d04-05-seller-sanitization-v1.json",
    "docs/contracts/bindings/capability-binding.v1.json",
    "docs/contracts/bindings/capability-binding.v2.json",
    "docs/contracts/bindings/capability-trace-manifest.v1.json",
    "docs/contracts/bindings/seat-bindings.v1.json",
    "docs/contracts/registries/sage-commercial-catalog-purchase-2026-12.v1.json",
    "docs/contracts/registries/sage-compatibility-matrix-v1.json",
    "docs/contracts/registries/sage-error-codes-v1.json",
    "docs/contracts/registries/sage-mcp-tools-v1.json",
)

STRUCTURED_FIXTURE_FILES: tuple[str, ...] = (
    "docs/contracts/sage-store-registration-access-v1.examples.json",
    "docs/contracts/fixtures/desktop-bearer/contract.fixtures.json",
    "docs/contracts/fixtures/matter-event-replay/contract.fixtures.json",
    "docs/contracts/fixtures/access-plan/contract.fixtures.json",
    "docs/contracts/fixtures/access-receipt/contract.fixtures.json",
    "docs/contracts/fixtures/deterministic-calculators/contract.fixtures.json",
    "docs/contracts/fixtures/identity-provisioning/contract.fixtures.json",
)


def _collect_local_refs(node: Any) -> list[str]:
    refs: list[str] = []
    if isinstance(node, list):
        for item in node:
            refs.extend(_collect_local_refs(item))
    elif isinstance(node, dict):
        for key, value in node.items():
            if key == "$ref" and isinstance(value, str):
                refs.append(value)
            else:
                refs.extend(_collect_local_refs(value))
    return refs


def _resolve_json_pointer(doc: dict[str, Any], pointer: str) -> Any:
    parts = [part.replace("~1", "/").replace("~0", "~") for part in pointer[2:].split("/") if part]
    current: Any = doc
    for part in parts:
        if not isinstance(current, dict) or part not in current:
            raise AssertionError(f"Unresolved JSON pointer {pointer!r} at {part!r}")
        current = current[part]
    return current


def test_all_22_schemas_are_valid_draft_2020_12_with_unique_ids_and_local_refs() -> None:
    schema_rows = list_pinned_contracts(kind="schema")
    assert len(schema_rows) == EXPECTED_SCHEMA_COUNT

    seen_ids: set[str] = set()
    for row in schema_rows:
        rel_file = row["file"]
        schema = load_schema(rel_file)
        assert schema.get("$schema") == "https://json-schema.org/draft/2020-12/schema", rel_file
        schema_id = schema.get("$id")
        assert isinstance(schema_id, str) and schema_id.startswith("urn:sage:contracts:"), rel_file
        assert schema_id not in seen_ids, f"Duplicate $id {schema_id!r} in {rel_file}"
        seen_ids.add(schema_id)

        check_schema(schema)
        for ref in _collect_local_refs(schema):
            assert ref.startswith("#/"), f"{rel_file}: non-local $ref {ref!r}"
            _resolve_json_pointer(schema, ref)


def test_all_16_schema_ref_files_are_explicitly_covered() -> None:
    rows_with_ref = [row for row in list_pinned_contracts() if row.get("schema_ref")]
    assert len(rows_with_ref) == EXPECTED_SCHEMA_REF_COUNT

    actual = {row["file"] for row in rows_with_ref}
    covered = set(DIRECT_SCHEMA_REF_FILES) | set(STRUCTURED_FIXTURE_FILES)
    assert actual == covered


@pytest.mark.parametrize("rel_file", DIRECT_SCHEMA_REF_FILES)
def test_direct_schema_ref_registries_bindings_and_rulesets_validate(rel_file: str) -> None:
    row = next(r for r in list_pinned_contracts() if r["file"] == rel_file)
    schema = load_schema(row["schema_ref"])
    doc = load_contract_json(rel_file)
    validator = build_validator(schema)
    errors = [err.message for err in validator.iter_errors(doc)]
    assert errors == [], f"{rel_file} failed {row['schema_ref']}: {errors[:5]}"


def test_store_registration_access_80_fixture_cases() -> None:
    schema = load_schema("docs/contracts/sage-store-registration-access-v1.schema.json")
    examples = load_contract_json("docs/contracts/sage-store-registration-access-v1.examples.json")
    validator = build_validator(schema)

    cases = examples["cases"]
    assert len(cases) == 80
    mismatches: list[str] = []
    for case in cases:
        record = apply_fixture_mutations(
            examples["records"][case["base"]],
            case.get("mutations", []),
        )
        got = "pass" if not list(validator.iter_errors(record)) else "fail"
        if got != case["expected"]["structural"]:
            mismatches.append(case["case_id"])
    assert mismatches == [], f"Structural mismatches: {mismatches}"


def test_desktop_bearer_schema_defs_and_fixtures() -> None:
    schema = load_schema("docs/contracts/sage-desktop-bearer-v1.schema.json")
    fixtures = load_contract_json("docs/contracts/fixtures/desktop-bearer/contract.fixtures.json")

    for def_name, key in (
        ("Endpoint", "endpoints"),
        ("Scope", "scopes"),
        ("RefusalCode", "refusal_codes"),
    ):
        sub_schema = {
            "$schema": schema["$schema"],
            "$defs": schema["$defs"],
            "$ref": f"#/$defs/{def_name}",
        }
        validator = build_validator(sub_schema)
        for idx, item in enumerate(schema[key]):
            errors = [err.message for err in validator.iter_errors(item)]
            assert errors == [], f"bearer.{key}[{idx}]: {errors[:3]}"

    codes = {row["code"]: row for row in schema["refusal_codes"]}
    for item in fixtures["refusal_envelopes"]:
        expected = item["expect"]
        row = codes[expected["code"]]
        assert expected["envelope"] in row["envelopes"], item["id"]

    matter_ref_re = re.compile(schema["matter_ref_pattern"])
    for item in fixtures["matter_ref_cases"]:
        assert bool(matter_ref_re.search(item["value"])) is item["valid"], item["value"]


def test_matter_event_replay_fixtures() -> None:
    schema = load_schema("docs/contracts/sage-matter-event-replay-v1.schema.json")
    fixtures = load_contract_json(
        "docs/contracts/fixtures/matter-event-replay/contract.fixtures.json"
    )
    export_validator = build_validator(schema)
    gate_schema = {
        "$schema": schema["$schema"],
        "$defs": schema["$defs"],
        "$ref": "#/$defs/GateReplayBundle",
    }
    gate_validator = build_validator(gate_schema)

    bases = {item["id"]: item["record"] for item in fixtures["valid_exports"]}
    for item in fixtures["valid_exports"]:
        errors = [err.message for err in export_validator.iter_errors(item["record"])]
        assert errors == [], f"valid_export:{item['id']}: {errors[:3]}"

    for item in fixtures["invalid_exports"]:
        mutated = apply_fixture_mutations(bases[item["base"]], item["mutations"])
        assert list(export_validator.iter_errors(mutated)), (
            f"invalid_export:{item['id']} was unexpectedly accepted"
        )

    for bundle in fixtures["rg_gate_bundles"]["valid_gate_replays"]:
        errors = [err.message for err in gate_validator.iter_errors(bundle)]
        assert errors == [], f"gate_bundle:{bundle['bundle_id']}: {errors[:3]}"


def test_access_plan_and_receipt_fixtures() -> None:
    plan_schema = load_schema("docs/contracts/sage-access-plan-v1.schema.json")
    plan_fixtures = load_contract_json("docs/contracts/fixtures/access-plan/contract.fixtures.json")
    plan_validator = build_validator(plan_schema)

    plan_bases = {item["id"]: item["record"] for item in plan_fixtures["valid_pulls"]}
    for item in plan_fixtures["valid_pulls"]:
        errors = [err.message for err in plan_validator.iter_errors(item["record"])]
        assert errors == [], f"plan_valid:{item['id']}: {errors[:3]}"
    for item in plan_fixtures["invalid_pulls"]:
        mutated = apply_fixture_mutations(plan_bases[item["base"]], item["mutations"])
        assert list(plan_validator.iter_errors(mutated)), (
            f"plan_invalid:{item['id']} was unexpectedly accepted"
        )

    rcpt_schema = load_schema("docs/contracts/sage-access-receipt-v1.schema.json")
    rcpt_fixtures = load_contract_json(
        "docs/contracts/fixtures/access-receipt/contract.fixtures.json"
    )
    rcpt_validator = build_validator(rcpt_schema)

    for valid_group, invalid_group in (
        ("valid_requests", "invalid_requests"),
        ("valid_responses", "invalid_responses"),
    ):
        bases = {item["id"]: item["record"] for item in rcpt_fixtures[valid_group]}
        for item in rcpt_fixtures[valid_group]:
            errors = [err.message for err in rcpt_validator.iter_errors(item["record"])]
            assert errors == [], f"rcpt_{valid_group}:{item['id']}: {errors[:3]}"
        for item in rcpt_fixtures[invalid_group]:
            mutated = apply_fixture_mutations(bases[item["base"]], item["mutations"])
            assert list(rcpt_validator.iter_errors(mutated)), (
                f"rcpt_{invalid_group}:{item['id']} was unexpectedly accepted"
            )


def test_deterministic_calculators_fixtures() -> None:
    schema = load_schema("docs/contracts/sage-deterministic-calculators-v1.schema.json")
    fixtures = load_contract_json(
        "docs/contracts/fixtures/deterministic-calculators/contract.fixtures.json"
    )
    validator = build_validator(schema)

    bases = {item["id"]: item["record"] for item in fixtures["valid_invocations"]}
    for item in fixtures["valid_invocations"]:
        errors = [err.message for err in validator.iter_errors(item["record"])]
        assert errors == [], f"calc_valid:{item['id']}: {errors[:3]}"
    for item in fixtures["invalid_invocations"]:
        mutated = apply_fixture_mutations(bases[item["base"]], item["mutations"])
        assert list(validator.iter_errors(mutated)), (
            f"calc_invalid:{item['id']} was unexpectedly accepted"
        )


def test_identity_provisioning_fixtures() -> None:
    schema = load_schema("docs/contracts/schemas/sage-identity-provisioning-v1.schema.json")
    fixtures = load_contract_json(
        "docs/contracts/fixtures/identity-provisioning/contract.fixtures.json"
    )
    validator = build_validator(schema)

    bases = {item["id"]: item["record"] for item in fixtures["valid_cases"]}
    for item in fixtures["valid_cases"]:
        errors = [err.message for err in validator.iter_errors(item["record"])]
        assert errors == [], f"prov_valid:{item['id']}: {errors[:3]}"
    for item in fixtures["invalid_cases"]:
        mutated = apply_fixture_mutations(bases[item["base"]], item["mutations"])
        assert list(validator.iter_errors(mutated)), (
            f"prov_invalid:{item['id']} was unexpectedly accepted"
        )
