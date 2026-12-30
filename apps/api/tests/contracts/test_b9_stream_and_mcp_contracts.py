"""Contract tests for B9 stream event sanitization and MCP workflow catalog pricing."""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.adapters.mcp import export_mcp_registry_document
from app.adapters.mcp.workflows import get_workflow_by_slug
from app.domain.video.stream_events import (
    EVENT_ASSEMBLY_STARTED,
    EVENT_SHOT_GENERATION_STARTED,
    assert_sanitized_event_payload,
    build_assembly_started_payload,
    build_shot_generation_started_payload,
)


def test_b9_stream_events_carry_shot_kind_locale_without_vendor_or_model() -> None:
    shot_payload = build_shot_generation_started_payload(
        shot_id=uuid4(),
        version=1,
        credits_reserved=200,
        shot_kind="avatar_talking_head",
        locale="en-US",
    )
    assert shot_payload["shot_kind"] == "avatar_talking_head"
    assert shot_payload["locale"] == "en-US"
    assert "provider_catalog_ref" not in shot_payload

    asm_payload = build_assembly_started_payload(
        shot_count=2,
        target_duration_seconds=15,
        transition_type="none",
        locale="en-US",
    )
    assert asm_payload["locale"] == "en-US"

    with pytest.raises(ValueError):
        assert_sanitized_event_payload(
            EVENT_SHOT_GENERATION_STARTED,
            {**shot_payload, "provider_catalog_ref": "secret-actor-123"},
        )
    with pytest.raises(ValueError):
        assert_sanitized_event_payload(
            EVENT_ASSEMBLY_STARTED,
            {**asm_payload, "model": "fake-avatar-v1"},
        )


def test_mcp_11_tools_schema_unchanged_and_new_workflows_priced_v3() -> None:
    doc = export_mcp_registry_document()
    assert doc["total_tools"] == 11
    assert doc["enabled_tools"] == 10

    av = get_workflow_by_slug("avatar-product-direct")
    assert av is not None
    assert av["unit_credits"] == 720
    assert av["price_card_version"] == "sell-provisional-v3"
    assert av["provisional"] is True

    dub = get_workflow_by_slug("multilingual-dubbing")
    assert dub is not None
    assert dub["unit_credits"] == 120
    assert dub["price_card_version"] == "sell-provisional-v3"
    assert dub["provisional"] is True
