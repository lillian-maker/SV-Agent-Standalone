from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from uuid import UUID

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.db.motion_reference_models import MotionReferencePresetRecord
from app.adapters.db.session import get_db_session
from app.adapters.db.tenant_guard import tenant_scope
from app.adapters.identity.rate_limiter import InMemoryProvisioningRateLimiter
from app.adapters.media.ffprobe import FfprobeMediaProbe
from app.api.routes import video_projects as video_project_routes
from app.main import create_app
from app.ports.media_intake import DownloadedMedia, MediaProbeResult
from app.settings import settings
from tests.helpers.local_oidc import LocalTestOidcIssuer
from tests.integration.api.conftest import (
    TEST_IDENTITY_HASH_KEY,
    TEST_RESOURCE_TICKET_SECRET,
    seed_bearer_identity,
)

pytestmark = pytest.mark.no_test_tenant_scope

TENANT_A = UUID("aaaa1000-0000-4000-8000-00000000000a")
TENANT_B = UUID("bbbb1000-0000-4000-8000-00000000000b")
BILLING_A = UUID("aaaa1000-0000-4000-8000-00000000001a")
BILLING_B = UUID("bbbb1000-0000-4000-8000-00000000001b")


def _strip_request_id(body: dict[str, object]) -> dict[str, object]:
    return {k: v for k, v in body.items() if k != "request_id"}


async def _setup_client(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    oidc_issuer: LocalTestOidcIssuer,
) -> AsyncClient:
    monkeypatch.setattr(settings, "environment", "test")
    monkeypatch.setattr(settings, "break_glass_access_enabled", False)
    monkeypatch.setattr(settings, "sage_desktop_oidc_issuer", oidc_issuer.issuer)
    monkeypatch.setattr(settings, "sage_desktop_oidc_jwks_uri", oidc_issuer.jwks_uri)
    monkeypatch.setattr(settings, "sage_desktop_oidc_audience", oidc_issuer.audience)
    monkeypatch.setattr(settings, "sage_desktop_jwks_allow_private_urls", True)
    monkeypatch.setattr(settings, "identity_hash_key", SecretStr(TEST_IDENTITY_HASH_KEY))
    monkeypatch.setattr(
        settings, "resource_ticket_secret", SecretStr(TEST_RESOURCE_TICKET_SECRET)
    )
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))

    request_session_factory = async_sessionmaker(
        bind=db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    hash_key = TEST_IDENTITY_HASH_KEY.encode("utf-8")
    async with request_session_factory() as seed_session:
        for tid, bid, uid, sub, email, name in (
            (TENANT_A, BILLING_A, "usr-preset-a", "sub-preset-a", "pa@example.test", "Tenant A"),
            (TENANT_B, BILLING_B, "usr-preset-b", "sub-preset-b", "pb@example.test", "Tenant B"),
        ):
            await seed_bearer_identity(
                seed_session,
                tenant_id=tid,
                billing_account_id=bid,
                user_id=uid,
                issuer=oidc_issuer.issuer,
                subject=sub,
                email=email,
                role="member",
                hash_key=hash_key,
                tenant_name=name,
            )
        await seed_session.commit()

    app = create_app()
    app.state.jwks_client = oidc_issuer.build_jwks_client()
    app.state.provisioning_rate_limiter = InMemoryProvisioningRateLimiter()

    async def _override_db() -> AsyncIterator[AsyncSession]:
        async with request_session_factory() as request_session:
            yield request_session

    app.dependency_overrides[get_db_session] = _override_db
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


def _headers(oidc_issuer: LocalTestOidcIssuer, sub: str, email: str, bid: UUID) -> dict[str, str]:
    token = oidc_issuer.sign(
        sub=sub,
        email=email,
        scope="desktop.commerce.read desktop.store",
    )
    return {
        "Authorization": f"Bearer {token}",
        "X-Billing-Account": str(bid),
        "X-Sage-Desktop-Version": "0.2.11",
        "X-Sage-Contract-Epoch": "1.4",
    }


async def test_motion_preset_crud_soft_delete_and_cross_tenant_404(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    async def fake_probe(self: FfprobeMediaProbe, media: DownloadedMedia) -> MediaProbeResult:
        return MediaProbeResult(
            duration_seconds=8.0,
            width=720,
            height=1280,
            video_codec="h264",
            has_audio=True,
        )

    monkeypatch.setattr(FfprobeMediaProbe, "probe", fake_probe)
    monkeypatch.setattr(video_project_routes.settings, "cos_bucket", "")

    oidc_issuer = LocalTestOidcIssuer()
    async with await _setup_client(db_session, monkeypatch, tmp_path, oidc_issuer) as client:
        headers_a = _headers(oidc_issuer, "sub-preset-a", "pa@example.test", BILLING_A)
        headers_b = _headers(oidc_issuer, "sub-preset-b", "pb@example.test", BILLING_B)

        # Fresh tenants see empty preset list (no cross-brand hardcoded items).
        assert (
            await client.get(
                "/api/v1/video-projects/motion-references/presets", headers=headers_a
            )
        ).json() == []

        mp4 = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2motion-a"
        uploaded_a = await client.post(
            "/api/v1/video-projects/motion-references",
            files={"file": ("a.mp4", mp4, "video/mp4")},
            headers=headers_a,
        )
        assert uploaded_a.status_code == 201
        key_a = uploaded_a.json()["object_key"]

        # Create preset uses desktop.store scope (no governance role required).
        created = await client.post(
            "/api/v1/video-projects/motion-references/presets",
            json={
                "preset_key": "studio_walk",
                "label": "Studio Walk 8s",
                "description": "Tenant A neutral preset",
                "duration_seconds": 8.0,
                "object_key": key_a,
                "storage_scope": "tenant",
            },
            headers=headers_a,
        )
        assert created.status_code == 201
        assert created.json()["object_key"] == key_a
        assert created.json()["storage_scope"] == "tenant"

        # Duplicate preset_key returns 409 MOTION_PRESET_CONFLICT.
        dup = await client.post(
            "/api/v1/video-projects/motion-references/presets",
            json={
                "preset_key": "studio_walk",
                "label": "Dup",
                "duration_seconds": 8.0,
                "object_key": key_a,
            },
            headers=headers_a,
        )
        assert dup.status_code == 409
        assert dup.json()["code"] == "MOTION_PRESET_CONFLICT"

        # API rejects storage_scope='raw'.
        raw_attempt = await client.post(
            "/api/v1/video-projects/motion-references/presets",
            json={
                "preset_key": "raw_bad",
                "label": "Raw",
                "duration_seconds": 8.0,
                "object_key": "legacy/raw/clip.mp4",
                "storage_scope": "raw",
            },
            headers=headers_a,
        )
        assert raw_attempt.status_code == 422
        assert raw_attempt.json()["code"] == "MOTION_REFERENCE_INVALID"

        # Tenant B cannot see Tenant A's preset.
        b_list = await client.get(
            "/api/v1/video-projects/motion-references/presets", headers=headers_b
        )
        assert b_list.status_code == 200
        assert b_list.json() == []

        # Cross-tenant DELETE returns identical 404 as non-existent key.
        del_cross = await client.delete(
            "/api/v1/video-projects/motion-references/presets/studio_walk",
            headers=headers_b,
        )
        del_missing = await client.delete(
            "/api/v1/video-projects/motion-references/presets/does_not_exist",
            headers=headers_b,
        )
        assert del_cross.status_code == del_missing.status_code == 404
        assert _strip_request_id(del_cross.json()) == _strip_request_id(del_missing.json())

        # Cross-tenant preset creation referencing Tenant A's object_key returns identical 404.
        ref_cross = await client.post(
            "/api/v1/video-projects/motion-references/presets",
            json={
                "preset_key": "stolen",
                "label": "Stolen",
                "duration_seconds": 8.0,
                "object_key": key_a,
            },
            headers=headers_b,
        )
        missing_key = f"tenants/{TENANT_B}/motion-references/{'0' * 64}.mp4"
        ref_missing = await client.post(
            "/api/v1/video-projects/motion-references/presets",
            json={
                "preset_key": "missing",
                "label": "Missing",
                "duration_seconds": 8.0,
                "object_key": missing_key,
            },
            headers=headers_b,
        )
        assert ref_cross.status_code == ref_missing.status_code == 404
        assert _strip_request_id(ref_cross.json()) == _strip_request_id(ref_missing.json())

        # Cross-tenant video project creation referencing Tenant A's object_key returns 404.
        proj_cross = await client.post(
            "/api/v1/video-projects",
            json={
                "scene_key": "fast_mode",
                "title": "Cross tenant motion ref",
                "brief": {
                    "prompt": "test",
                    "motion_reference_object_key": key_a,
                },
            },
            headers=headers_b,
        )
        assert proj_cross.status_code == 404
        assert proj_cross.json()["code"] == "MOTION_REFERENCE_NOT_FOUND"

        # Tenant A soft-deletes preset: row stays in DB with is_active=False.
        del_ok = await client.delete(
            "/api/v1/video-projects/motion-references/presets/studio_walk",
            headers=headers_a,
        )
        assert del_ok.status_code == 204
        assert (
            await client.get(
                "/api/v1/video-projects/motion-references/presets", headers=headers_a
            )
        ).json() == []
        with tenant_scope(TENANT_A):
            row = (
                await db_session.execute(
                    select(MotionReferencePresetRecord).where(
                        MotionReferencePresetRecord.tenant_id == TENANT_A,
                        MotionReferencePresetRecord.preset_key == "studio_walk",
                    )
                )
            ).scalar_one()
        assert row.is_active is False


async def test_tenant_a_cannot_read_tenant_b_object_via_legacy_prefix_fallback(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    import httpx

    from app.adapters.storage.object_store import DualWriteObjectStore, build_object_store

    filename = f"{'d' * 64}.mp4"
    requested_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested_paths.append(request.url.path)
        # Only Tenant B's object exists under the legacy prefix.
        if request.url.path == f"/sv-agent/prod/media/tenants/{TENANT_B}/motion-references/{filename}":
            return httpx.Response(200, content=b"tenant-b-secret-video")
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:

        def _fake_store(root: Path) -> DualWriteObjectStore:
            return build_object_store(
                root,
                bucket="demo-1250000000",
                region="ap-singapore",
                secret_id="AKIDtest",
                secret_key="secret-key",
                prefix="product-video-workbench/media",
                legacy_read_prefixes=("sv-agent/prod/media",),
                client=http_client,
            )

        monkeypatch.setattr(video_project_routes, "_object_store", _fake_store)
        oidc_issuer = LocalTestOidcIssuer()
        async with await _setup_client(db_session, monkeypatch, tmp_path, oidc_issuer) as client:
            headers_a = _headers(oidc_issuer, "sub-preset-a", "pa@example.test", BILLING_A)
            headers_b = _headers(oidc_issuer, "sub-preset-b", "pb@example.test", BILLING_B)

            resp_a = await client.get(
                f"/api/v1/video-projects/motion-references/{filename}",
                headers=headers_a,
            )
            assert resp_a.status_code == 404
            assert all(str(TENANT_B) not in path for path in requested_paths)

            resp_b = await client.get(
                f"/api/v1/video-projects/motion-references/{filename}",
                headers=headers_b,
            )
            assert resp_b.status_code == 200
            assert resp_b.content == b"tenant-b-secret-video"

