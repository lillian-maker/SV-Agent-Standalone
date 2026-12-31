"""F-ACC-009 TDD tests: shot/version media URLs, project thumbnails, tenant isolation, waiver 409."""

from __future__ import annotations

import hashlib
import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.adapters.db.points_ledger_models import CreditWaiverEntryRecord
from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.session import get_db_session
from app.adapters.db.tenant_guard import bind_session_tenant
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.db.video_shot_repository import VideoShotRepository
from app.adapters.identity.rate_limiter import InMemoryProvisioningRateLimiter
from app.adapters.identity.web_rate_limiter import InMemoryWebAuthRateLimiter
from app.application.video_shots import ShotCreateInput, VideoShotService
from app.domain.video.projects import FactBindingMode, VideoProject
from app.domain.video.scenes import SceneKey
from app.domain.video.shots import ShotStatus
from app.main import create_app
from app.settings import settings
from tests.helpers.local_oidc import LocalTestWebOidcProvider
from tests.integration.api.conftest import (
    TEST_IDENTITY_HASH_KEY,
    TEST_RESOURCE_TICKET_SECRET,
    seed_bearer_identity,
)
from tests.integration.api.test_web_session_auth import (
    HTTPS_ORIGIN,
    WEB_SESSION_SECRET,
    _complete_login,
)


def _db_url() -> str:
    return (
        os.environ.get("SV_CONCURRENCY_TEST_DATABASE_URL")
        or os.environ.get("TEST_DATABASE_URL")
        or os.environ["REM_DATABASE_URL"]
    )


async def _make_tenant_client(
    app: object,
    factory: async_sessionmaker[AsyncSession],
    provider: LocalTestWebOidcProvider,
    *,
    tag: str,
) -> tuple[AsyncClient, UUID]:
    tid = uuid4()
    billing_id = uuid4()
    sub = f"ffixb009-{tag}-{uuid4().hex[:6]}"
    email = f"{sub}@example.com"
    async with factory() as s, s.begin():
        await seed_bearer_identity(
            s,
            tenant_id=tid,
            billing_account_id=billing_id,
            user_id=f"u-{sub}",
            subject=sub,
            email=email,
            issuer=provider.issuer,
            role="owner",
            hash_key=TEST_IDENTITY_HASH_KEY.encode("utf-8"),
        )
        bind_session_tenant(s, tid)
        await PointsLedgerRepository(s, tenant_id=tid).set_tenant_synthetic_credit_limit(5000)

    client = AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN)  # type: ignore[arg-type]
    code, state, _nonce = await _complete_login(client, provider, sub=sub, email=email)
    cb = await client.get(
        "/api/v1/auth/callback", params={"code": code, "state": state}, follow_redirects=False
    )
    assert cb.status_code == 302
    return client, tid


async def test_shot_and_version_media_urls_bytes_cross_tenant_and_waiver(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    provider = LocalTestWebOidcProvider()

    monkeypatch.setattr(settings, "environment", "test")
    monkeypatch.setattr(settings, "break_glass_access_enabled", False)
    monkeypatch.setattr(settings, "identity_hash_key", SecretStr(TEST_IDENTITY_HASH_KEY))
    monkeypatch.setattr(settings, "resource_ticket_secret", SecretStr(TEST_RESOURCE_TICKET_SECRET))
    monkeypatch.setattr(settings, "web_session_secret", SecretStr(WEB_SESSION_SECRET))
    monkeypatch.setattr(settings, "sage_web_auth_enabled", True)
    monkeypatch.setattr(settings, "sage_web_oidc_issuer", provider.issuer)
    monkeypatch.setattr(settings, "sage_web_oidc_auth_endpoint", provider.auth_endpoint)
    monkeypatch.setattr(settings, "sage_web_oidc_token_endpoint", provider.token_endpoint)
    monkeypatch.setattr(settings, "sage_web_oidc_jwks_uri", provider.jwks_uri)
    monkeypatch.setattr(settings, "sage_web_oidc_client_id", provider.client_id)
    monkeypatch.setattr(settings, "sage_web_oidc_client_secret", SecretStr(provider.client_secret))
    monkeypatch.setattr(settings, "sage_web_oidc_audience", provider.audience)
    monkeypatch.setattr(settings, "sage_web_oidc_redirect_uri", provider.redirect_uri)
    monkeypatch.setattr(settings, "web_allowed_origins", HTTPS_ORIGIN)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))

    app = create_app()
    app.state.web_auth_rate_limiter = InMemoryWebAuthRateLimiter()
    app.state.provisioning_rate_limiter = InMemoryProvisioningRateLimiter()
    app.state.web_oidc_token_client = provider.build_token_client()
    app.state.web_jwks_client = provider.build_jwks_client()

    async def override_session() -> AsyncIterator[AsyncSession]:
        async with factory() as s:
            yield s

    app.dependency_overrides[get_db_session] = override_session

    alice, tid_a = await _make_tenant_client(app, factory, provider, tag="alice")
    bob, _tid_b = await _make_tenant_client(app, factory, provider, tag="bob")
    anon = AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN)

    try:
        now = datetime.now(UTC)
        v1_clip = b"\x00\x00\x00\x18ftypmp42-v1-clip-bytes"
        v1_kf = b"\x89PNG\r\n\x1a\nv1-keyframe"
        v2_clip = b"\x00\x00\x00\x18ftypmp42-v2-clip-bytes"
        v2_kf = b"\x89PNG\r\n\x1a\nv2-keyframe"

        async with factory() as s, s.begin():
            bind_session_tenant(s, tid_a)
            project = VideoProject.create(
                scene=SceneKey.FAST_MODE,
                title="Media URL project",
                brief={"prompt": "test", "aspect_ratio": "9:16", "duration_seconds": 15},
                fact_binding_mode=FactBindingMode.EXEMPT,
                target_duration_seconds=15,
                now=now,
            )
            await VideoProjectRepository(s, tenant_id=tid_a).add(project)
            svc = VideoShotService(s, tenant_id=tid_a)
            shot = await svc.create_shot(
                project.id,
                ShotCreateInput(
                    visual_prompt="Bottle spin", voiceover_text="", caption_text="", duration_seconds=5
                ),
            )
            s_repo = VideoShotRepository(s, tenant_id=tid_a)

            # Version 1
            d1 = await svc.dispatch_shot_generation(project.id, shot.id)
            rel_c1 = f"tenants/{tid_a}/{project.id}/shots/{shot.id}/v1/clip.mp4"
            rel_k1 = f"tenants/{tid_a}/{project.id}/shots/{shot.id}/v1/keyframe.png"
            for rel, raw in ((rel_c1, v1_clip), (rel_k1, v1_kf)):
                p = tmp_path / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(raw)
            await s_repo.update_shot_version(
                d1.version.id,
                values={
                    "status": ShotStatus.SUCCEEDED.value,
                    "clip_storage_path": rel_c1,
                    "clip_sha256": hashlib.sha256(v1_clip).hexdigest(),
                    "keyframe_storage_path": rel_k1,
                    "keyframe_sha256": hashlib.sha256(v1_kf).hexdigest(),
                    "finished_at": now,
                },
                updated_at=now,
            )
            await s_repo.update_shot(project.id, shot.id, values={"status": ShotStatus.SUCCEEDED.value})

            # Version 2
            d2 = await svc.dispatch_shot_generation(project.id, shot.id, regenerate_reason="regen")
            rel_c2 = f"tenants/{tid_a}/{project.id}/shots/{shot.id}/v2/clip.mp4"
            rel_k2 = f"tenants/{tid_a}/{project.id}/shots/{shot.id}/v2/keyframe.png"
            for rel, raw in ((rel_c2, v2_clip), (rel_k2, v2_kf)):
                p = tmp_path / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(raw)
            await s_repo.update_shot_version(
                d2.version.id,
                values={
                    "status": ShotStatus.SUCCEEDED.value,
                    "clip_storage_path": rel_c2,
                    "clip_sha256": hashlib.sha256(v2_clip).hexdigest(),
                    "keyframe_storage_path": rel_k2,
                    "keyframe_sha256": hashlib.sha256(v2_kf).hexdigest(),
                    "finished_at": now,
                },
                updated_at=now,
            )
            await s_repo.update_shot(project.id, shot.id, values={"status": ShotStatus.SUCCEEDED.value})

        # 1. Shot list exposes same-origin relative clip_url & keyframe_url.
        shots_resp = await alice.get(f"/api/v1/video-projects/{project.id}/shots")
        assert shots_resp.status_code == 200
        shot_item = shots_resp.json()["items"][0]
        assert shot_item["clip_url"] is not None, f"clip_url was null: {shot_item}"
        assert shot_item["keyframe_url"] is not None, f"keyframe_url was null: {shot_item}"
        assert shot_item["clip_url"].startswith("/api/v1/")
        assert shot_item["keyframe_url"].startswith("/api/v1/")

        # 2. Version history exposes distinct relative URLs for v1 and v2.
        vers_resp = await alice.get(
            f"/api/v1/video-projects/{project.id}/shots/{shot.id}/versions"
        )
        assert vers_resp.status_code == 200
        by_ver = {item["version"]: item for item in vers_resp.json()["items"]}
        assert by_ver[1]["clip_url"].startswith("/api/v1/")
        assert by_ver[2]["clip_url"].startswith("/api/v1/")
        assert by_ver[1]["clip_url"] != by_ver[2]["clip_url"]

        # 3. Fetching each URL returns the exact version bytes.
        assert (await alice.get(by_ver[1]["clip_url"])).content == v1_clip
        assert (await alice.get(by_ver[1]["keyframe_url"])).content == v1_kf
        assert (await alice.get(by_ver[2]["clip_url"])).content == v2_clip
        assert (await alice.get(by_ver[2]["keyframe_url"])).content == v2_kf

        # 4. Project list thumbnail_url is populated (fallback to shot keyframe).
        plist = await alice.get("/api/v1/studio/video-projects")
        assert plist.status_code == 200
        pitem = next(p for p in plist.json()["items"] if p["id"] == str(project.id))
        assert pitem["thumbnail_url"] is not None
        assert pitem["thumbnail_url"].startswith("/api/v1/")

        # 5. Cross-tenant gets 404; unauthenticated gets 401.
        assert (await bob.get(by_ver[2]["clip_url"])).status_code == 404
        assert (await anon.get(by_ver[2]["clip_url"])).status_code == 401

        # 6. Waived shot version returns 409 ARTIFACT_WAIVED_NOT_DELIVERABLE.
        async with factory() as s, s.begin():
            bind_session_tenant(s, tid_a)
            s.add(
                CreditWaiverEntryRecord(
                    id=uuid4(),
                    tenant_id=tid_a,
                    billing_account_id=uuid4(),
                    original_reservation_id=uuid4(),
                    project_id=project.id,
                    credits=125,
                    price_card_version="sell-provisional-v1",
                    waiver_status="waived",
                    waiver_reason_code="WAIVER_TECH_REVIEW_FAILED",
                    entry_metadata={
                        "shot_version_id": str(d1.version.id),
                        "assembled_sha256": hashlib.sha256(v1_clip).hexdigest(),
                    },
                    created_at=now,
                )
            )
            await s.flush()

        w_resp = await alice.get(by_ver[1]["clip_url"])
        assert w_resp.status_code == 409
        assert w_resp.json()["code"] == "ARTIFACT_WAIVED_NOT_DELIVERABLE"
    finally:
        await alice.aclose()
        await bob.aclose()
        await anon.aclose()
        await engine.dispose()
