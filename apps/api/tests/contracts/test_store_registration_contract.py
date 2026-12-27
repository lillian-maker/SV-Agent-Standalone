from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.ci.scan_seller_sanitization import (
    build_extra_neutrality_rules,
    load_soul_rules,
    scan_text,
)

from tests.contracts.loader import build_validator, load_schema

REGISTRATION_FILE = REPO_ROOT / "config" / "sage-store-registration.workbench.json"
SCHEMA_FILE = "docs/contracts/sage-store-registration-access-v1.schema.json"
ALLOWED_INTERFACE_IDS = frozenset({"desktop-wb-v1", "mcp-v1", "sage-pack-v1"})


def test_store_workbench_registration_validates_against_soul_contract() -> None:
    assert REGISTRATION_FILE.is_file(), f"Missing {REGISTRATION_FILE}"
    raw_text = REGISTRATION_FILE.read_text(encoding="utf-8")
    doc = json.loads(raw_text)

    schema = load_schema(SCHEMA_FILE)
    catalog_validator = build_validator(
        {
            "$schema": schema["$schema"],
            "$defs": schema["$defs"],
            "$ref": "#/$defs/CatalogRecord",
        }
    )
    errors = list(catalog_validator.iter_errors(doc))
    assert errors == [], f"Schema errors: {[e.message for e in errors]}"

    assert doc["asset_type"] == "workbench"
    assert "publication_ref" not in doc

    interface_ids = {item["object_id"] for item in doc["interface_refs"]}
    assert interface_ids, "interface_refs must not be empty"
    assert interface_ids <= ALLOWED_INTERFACE_IDS
    assert not any(iface.startswith("gap-") for iface in interface_ids)

    # All declared entries must have matching top-level *_ref fields.
    decl_to_ref = {
        "io": "io_contract_ref",
        "host": "host_requirements_ref",
        "runtime": "runtime_requirements_ref",
        "compatibility": "compatibility_ref",
        "dependencies": "dependency_contract_ref",
        "permissions": "permission_requirements_ref",
        "data_processing": "data_processing_ref",
    }
    for decl_key, ref_key in decl_to_ref.items():
        decl = doc["declarations"][decl_key]
        if decl["status"] == "declared":
            assert doc[ref_key] == decl["contract_ref"]
        else:
            assert ref_key not in doc

    # Negative mutations must fail schema validation.
    bad_type = copy.deepcopy(doc)
    bad_type["asset_type"] = "not_a_real_type"
    assert list(catalog_validator.iter_errors(bad_type))

    bad_extra = copy.deepcopy(doc)
    bad_extra["secret"] = "should-fail"
    assert list(catalog_validator.iter_errors(bad_extra))

    # Seller-surface sanitization (D04-05) must report zero hard blocks.
    soul_root = Path(os.environ["SOUL_CONTRACTS_ROOT"]).resolve()
    rules = (*load_soul_rules(soul_root), *build_extra_neutrality_rules())
    findings = scan_text(raw_text, rules, surface=str(REGISTRATION_FILE.name))
    assert [f for f in findings if f.severity == "hard_block"] == []
