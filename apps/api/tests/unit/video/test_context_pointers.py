from __future__ import annotations

import ast
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from app.domain.video.context_pointers import (
    ContextPointerValidationError,
    EcosystemContextPointers,
    validate_context_pointers,
)

REPO_ROOT = Path(__file__).resolve().parents[4]
APP_ROOT = REPO_ROOT / "apps" / "api" / "app"


def test_valid_five_context_pointers_preserved_verbatim() -> None:
    tenant_id = uuid4()
    parsed = validate_context_pointers(
        {
            "tenant_id": str(tenant_id),
            "scope_id": "scope-demo-01",
            "matter_id": "matter:2026/01",
            "case_id": "case_abc-123.v1",
            "metric_version": "metrics-v1.0",
        },
        authenticated_tenant_id=tenant_id,
    )
    assert isinstance(parsed, EcosystemContextPointers)
    assert parsed.tenant_id == tenant_id
    assert parsed.scope_id == "scope-demo-01"
    assert parsed.matter_id == "matter:2026/01"
    assert parsed.case_id == "case_abc-123.v1"
    assert parsed.metric_version == "metrics-v1.0"
    assert parsed.to_dict() == {
        "tenant_id": str(tenant_id),
        "scope_id": "scope-demo-01",
        "matter_id": "matter:2026/01",
        "case_id": "case_abc-123.v1",
        "metric_version": "metrics-v1.0",
    }


def test_omitted_optional_pointers_stay_none_without_inference() -> None:
    tenant_id = uuid4()
    parsed = validate_context_pointers(None, authenticated_tenant_id=tenant_id)
    assert parsed.tenant_id == tenant_id
    assert parsed.scope_id is None
    assert parsed.matter_id is None
    assert parsed.case_id is None
    assert parsed.metric_version is None

    partial = validate_context_pointers(
        {"case_id": "case-only-01"},
        authenticated_tenant_id=tenant_id,
    )
    assert partial.tenant_id == tenant_id
    assert partial.case_id == "case-only-01"
    assert partial.scope_id is None
    assert partial.matter_id is None
    assert partial.metric_version is None


def test_mismatched_tenant_id_rejected_with_account_mismatch() -> None:
    active_tenant = UUID("11111111-1111-4111-8111-111111111111")
    other_tenant = UUID("22222222-2222-4222-8222-222222222222")
    with pytest.raises(ContextPointerValidationError) as exc_info:
        validate_context_pointers(
            {"tenant_id": str(other_tenant), "case_id": "case-1"},
            authenticated_tenant_id=active_tenant,
        )
    assert exc_info.value.code == "ACCOUNT_MISMATCH"


@pytest.mark.parametrize(
    "bad_payload",
    [
        {"tenant_id": "not-a-uuid"},
        {"scope_id": ""},
        {"scope_id": "   "},
        {"matter_id": "has space"},
        {"case_id": "../escape"},
        {"case_id": "https://evil.example/case"},
        {"metric_version": "v1\nline2"},
        {"scope_id": "a" * 129},
        {"unknown_extra": "nope"},
        {"scope_id": 123},
    ],
)
def test_invalid_pointer_formats_rejected(bad_payload: dict[str, object]) -> None:
    tenant_id = uuid4()
    with pytest.raises(ContextPointerValidationError) as exc_info:
        validate_context_pointers(bad_payload, authenticated_tenant_id=tenant_id)
    assert exc_info.value.code == "CONTEXT_POINTER_INVALID"


def test_no_app_code_mutates_context_pointers_after_creation() -> None:
    """Architecture guard: zero `.context_pointers =` assignments or UPDATE statements."""
    attr_mutations: list[str] = []
    sql_mutations: list[str] = []

    for py_path in sorted(APP_ROOT.rglob("*.py")):
        source = py_path.read_text(encoding="utf-8")
        rel = str(py_path.relative_to(REPO_ROOT))
        tree = ast.parse(source, filename=rel)
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Attribute) and target.attr == "context_pointers":
                        attr_mutations.append(f"{rel}:{node.lineno}")
            elif isinstance(node, ast.AnnAssign):
                if (
                    isinstance(node.target, ast.Attribute)
                    and node.target.attr == "context_pointers"
                ):
                    attr_mutations.append(f"{rel}:{node.lineno}")
            elif isinstance(node, ast.AugAssign):
                if (
                    isinstance(node.target, ast.Attribute)
                    and node.target.attr == "context_pointers"
                ):
                    attr_mutations.append(f"{rel}:{node.lineno}")
            elif isinstance(node, ast.Call):
                if isinstance(node.func, ast.Attribute) and node.func.attr == "values":
                    for kw in node.keywords:
                        if kw.arg == "context_pointers":
                            sql_mutations.append(f"{rel}:{node.lineno}")

    assert attr_mutations == [], f"Mutable context_pointers attribute writes found: {attr_mutations}"
    assert sql_mutations == [], f"SQL UPDATE context_pointers writes found: {sql_mutations}"
