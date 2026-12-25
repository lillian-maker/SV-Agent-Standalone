from __future__ import annotations

import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from apps.api.tests.contracts.loader import (
    ContractRootError,
    get_soul_contracts_root,
    load_contract_json,
)

INGRESS_SCHEMA_FILE = (
    "docs/contracts/schemas/sage-ingress-routing-contract-v1.schema.json"
)


def test_ingress_contract_schema_loads_and_matches_epoch14_invariants() -> None:
    schema = load_contract_json(INGRESS_SCHEMA_FILE)
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert schema["contract_version"] == "1.4"
    assert schema["properties"]["deployment_agnostic"]["const"] is True
    assert (
        schema["properties"]["log_redaction"]["properties"]["access_log_format"][
            "const"
        ]
        == "sage_no_query"
    )


def test_ingress_contract_fails_closed_without_soul_root(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SAGE_REQUIRE_CONTRACTS", "1")
    monkeypatch.delenv("SOUL_CONTRACTS_ROOT", raising=False)

    with pytest.raises(ContractRootError, match="SOUL_CONTRACTS_ROOT is not set"):
        get_soul_contracts_root()
