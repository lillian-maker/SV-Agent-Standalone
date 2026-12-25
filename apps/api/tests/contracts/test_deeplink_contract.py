from __future__ import annotations

from pathlib import Path

import pytest

from app.domain.sage_contracts.deeplink import (
    parse_sage_deeplink,
    parse_store_access_plan_deeplink,
)
from tests.contracts.loader import build_validator, load_schema

REPO_ROOT = Path(__file__).resolve().parents[4]
DEEPLINK_SCHEMA_FILE = "docs/contracts/schemas/sage-deeplink-uri-v1.schema.json"


@pytest.mark.parametrize(
    ("raw_uri", "expected_code"),
    [
        ("sage://store/access-plan?code=AP-20261226-ABCD", "AP-20261226-ABCD"),
        ("sage://store/access-plan?code=AP-20261226-12AB34CD", "AP-20261226-12AB34CD"),
        ("sage://store/access-plan?code=AP-20260101-9Z8Y7X", "AP-20260101-9Z8Y7X"),
    ],
)
def test_valid_deeplinks_match_schema(raw_uri: str, expected_code: str) -> None:
    schema = load_schema(DEEPLINK_SCHEMA_FILE)
    validator = build_validator(schema)

    intake = parse_sage_deeplink(raw_uri)
    assert list(validator.iter_errors(intake)) == []
    assert intake["accepted"] is True
    assert intake["plan_code"] == expected_code
    assert intake["length"] == len(raw_uri)
    assert intake["side_effects"] == "intake_ticket_only"

    parsed = parse_store_access_plan_deeplink(raw_uri)
    assert parsed is not None
    assert list(validator.iter_errors(parsed)) == []
    assert parsed["query"]["code"] == expected_code


@pytest.mark.parametrize(
    ("raw_uri", "expected_reason"),
    [
        ("https://store.example.com/access-plan?code=AP-20261226-ABCD", "unsupported_scheme"),
        ("sage://workbench/video?code=AP-20261226-ABCD", "unsupported_host"),
        ("sage://store/other?code=AP-20261226-ABCD", "unsupported_route"),
        ("sage://workflows/demo", "forbidden_legacy_workflows_route"),
        ("sage://store/workflows/demo", "forbidden_legacy_workflows_route"),
        ("sage://workflow/demo", "forbidden_legacy_workflows_route"),
        ("sage://store/access-plan?code=BAD", "plan_code_invalid"),
        ("sage://store/access-plan?code=AP-20261226-%41BCD", "plan_code_invalid"),
        ("sage://store/access-plan?code=AP-20261226-ABCD&extra=1", "query_parameter_forbidden"),
        ("sage://store/access-plan", "query_parameter_forbidden"),
        ("sage://store/access-plan?foo=bar", "query_parameter_forbidden"),
        ("sage://store/access-plan?code=AP-20261226-ABCD#frag", "malformed_uri"),
        ("sage://store/access-plan?code=AP-20261226-AB%ZZ", "malformed_uri"),
        ("sage://store/access-plan?code=" + "A" * 240, "uri_too_long"),
        ("", "malformed_uri"),
        ("not-a-uri", "malformed_uri"),
    ],
)
def test_invalid_deeplinks_reject_without_side_effects(
    raw_uri: str,
    expected_reason: str,
) -> None:
    schema = load_schema(DEEPLINK_SCHEMA_FILE)
    validator = build_validator(schema)

    rejection = parse_sage_deeplink(raw_uri)
    assert list(validator.iter_errors(rejection)) == []
    assert rejection["accepted"] is False
    assert rejection["reason_code"] == expected_reason
    assert rejection["side_effects"] == "none"
    assert parse_store_access_plan_deeplink(raw_uri) is None


def test_repo_emits_no_forbidden_deeplinks() -> None:
    schema = load_schema(DEEPLINK_SCHEMA_FILE)
    forbidden = list(schema["metadata"]["forbidden_route_prefixes"]) + ["sage://workbench/"]
    hits: list[str] = []
    for root in (REPO_ROOT / "apps" / "api" / "app", REPO_ROOT / "apps" / "web" / "src"):
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            if path.name in {"deeplink.py", "deeplink.ts"} or "__tests__" in path.parts:
                continue
            if path.suffix not in {".py", ".ts", ".tsx", ".js", ".jsx", ".html"}:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            for prefix in forbidden:
                if prefix in text:
                    hits.append(f"{path.relative_to(REPO_ROOT)}: {prefix}")
    assert hits == [], f"Forbidden deeplink prefixes found in source: {hits}"
