"""TDD reproduction tests for PROD-019 (TODO-P1-20): Media Asset Library.

These tests are intentionally red before M3-2 design approval and implementation.
"""

from __future__ import annotations

from app.adapters.db import (  # noqa: F401
    governance_models,
    identity_models,
    models,
    motion_reference_models,
    provider_credential_models,
    sv_agent_models,
    tenant_models,
    video_generation_models,
    video_project_models,
)
from app.adapters.db.base import Base
from app.adapters.db.tenant_guard import DIRECT_TENANT_BUSINESS_TABLES
from app.api.auth import ROUTE_AUTH_POLICIES


def test_media_assets_and_asset_renditions_tables_registered_in_metadata() -> None:
    tables = Base.metadata.tables
    assert "media_assets" in tables, "PROD-019: missing tenant-scoped media_assets table"
    assert "asset_renditions" in tables, "PROD-019: missing asset_renditions table"
    assert "media_assets" in DIRECT_TENANT_BUSINESS_TABLES, (
        "PROD-019: media_assets must be registered in DIRECT_TENANT_BUSINESS_TABLES"
    )


def test_media_asset_routes_registered_in_route_auth_policies() -> None:
    assert ("GET", "/api/v1/media-assets") in ROUTE_AUTH_POLICIES, (
        "PROD-019: missing GET /api/v1/media-assets route policy"
    )
    assert ("GET", "/api/v1/media-assets/{asset_id}/file") in ROUTE_AUTH_POLICIES, (
        "PROD-019: missing GET /api/v1/media-assets/{asset_id}/file route policy"
    )
