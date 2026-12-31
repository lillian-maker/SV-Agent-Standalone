"""F-ACC-004 TDD tests: multishot assemble revision/dispatch_seq, concurrency, retry, IntegrityError."""

from __future__ import annotations

import asyncio
import hashlib
import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.session import get_db_session
from app.adapters.db.tenant_guard import bind_session_tenant
from app.adapters.db.video_project_models import VideoProjectOutboxEventRecord
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.db.video_shot_repository import VideoShotRepository
from app.adapters.identity.web_rate_limiter import InMemoryWebAuthRateLimiter
from app.application.outbox import publish_pending_video_project_outbox
from app.application.video_shots import ShotCreateInput, VideoShotService
from app.domain.video.projects import FactBindingMode, VideoProject, VideoProjectStatus
from app.domain.video.scenes import SceneKey, StepKey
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
    url = (
        os.environ.get("SV_CONCURRENCY_TEST_DATABASE_URL")
        or os.environ.get("TEST_DATABASE_URL")
        or os.environ.get("REM_DATABASE_URL")
    )
    assert url, "TEST_DATABASE_URL or SV_CONCURRENCY_TEST_DATABASE_URL is required"
    return url


async def _build_committed_web_client(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> tuple[AsyncClient, async_sessionmaker[AsyncSession], Any, UUID, str]:
    db_url = _db_url()
    engine = create_async_engine(db_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    provider = LocalTestWebOidcProvider()

    monkeypatch.setattr(settings, "environment", "test")
    monkeypatch.setattr(settings, "break_glass_access_enabled", False)
    monkeypatch.setattr(settings, "identity_hash_key", SecretStr(TEST_IDENTITY_HASH_KEY))
    monkeypatch.setattr(
        settings, "resource_ticket_secret", SecretStr(TEST_RESOURCE_TICKET_SECRET)
    )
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

    from app.adapters.identity.rate_limiter import InMemoryProvisioningRateLimiter

    app = create_app()
    app.state.web_auth_rate_limiter = InMemoryWebAuthRateLimiter()
    app.state.provisioning_rate_limiter = InMemoryProvisioningRateLimiter()
    app.state.web_oidc_token_client = provider.build_token_client()
    app.state.web_jwks_client = provider.build_jwks_client()

    async def override_session() -> AsyncIterator[AsyncSession]:
        async with factory() as s:
            yield s

    app.dependency_overrides[get_db_session] = override_session

    tid = uuid4()
    billing_id = uuid4()
    user_id = f"ffixb-u-{tid.hex[:8]}"
    sub = f"ffixb-sub-{tid.hex[:8]}"
    email = f"ffixb-{tid.hex[:6]}@example.com"
    async with factory() as s, s.begin():
        await seed_bearer_identity(
            s,
            tenant_id=tid,
            billing_account_id=billing_id,
            user_id=user_id,
            subject=sub,
            email=email,
            issuer=provider.issuer,
            role="owner",
            hash_key=TEST_IDENTITY_HASH_KEY.encode("utf-8"),
        )
        bind_session_tenant(s, tid)
        await PointsLedgerRepository(s, tenant_id=tid).set_tenant_synthetic_credit_limit(5000)

    client = AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN)
    code, state, _nonce = await _complete_login(client, provider, sub=sub, email=email)
    cb = await client.get(
        "/api/v1/auth/callback", params={"code": code, "state": state}, follow_redirects=False
    )
    assert cb.status_code == 302
    csrf_resp = await client.get("/api/v1/auth/csrf")
    assert csrf_resp.status_code == 200
    csrf_token = str(csrf_resp.json()["csrf_token"])
    return client, factory, engine, tid, csrf_token


def _csrf(csrf_token: str, idem: str) -> dict[str, str]:
    return {
        "Origin": HTTPS_ORIGIN,
        "X-CSRF-Token": csrf_token,
        "Idempotency-Key": idem,
    }


async def _seed_succeeded_multishot_project(
    factory: async_sessionmaker[AsyncSession],
    tid: UUID,
    tmp_path: Path,
) -> UUID:
    now = datetime.now(UTC)
    async with factory() as s, s.begin():
        bind_session_tenant(s, tid)
        project = VideoProject.create(
            scene=SceneKey.FAST_MODE,
            title="Assemble test project",
            brief={"prompt": "test", "aspect_ratio": "9:16", "duration_seconds": 15},
            fact_binding_mode=FactBindingMode.EXEMPT,
            target_duration_seconds=15,
            sell_price_card_version="sell-provisional-v1",
            now=now,
        )
        await VideoProjectRepository(s, tenant_id=tid).add(project)
        svc = VideoShotService(s, tenant_id=tid)
        for idx in range(1, 4):
            shot = await svc.create_shot(
                project.id,
                ShotCreateInput(
                    visual_prompt=f"Shot {idx}",
                    voiceover_text="",
                    caption_text="",
                    duration_seconds=5,
                ),
            )
            dispatched = await svc.dispatch_shot_generation(project.id, shot.id)
            rel = f"tenants/{tid}/{project.id}/shots/{shot.id}/v1/clip.mp4"
            full = tmp_path / rel
            full.parent.mkdir(parents=True, exist_ok=True)
            clip_bytes = f"fake-clip-{idx}".encode()
            full.write_bytes(clip_bytes)
            sha = hashlib.sha256(clip_bytes).hexdigest()
            s_repo = VideoShotRepository(s, tenant_id=tid)
            await s_repo.update_shot_version(
                dispatched.version.id,
                values={
                    "status": ShotStatus.SUCCEEDED.value,
                    "clip_storage_path": rel,
                    "clip_sha256": sha,
                    "clip_duration_seconds": 5.0,
                    "finished_at": now,
                },
                updated_at=now,
            )
            await s_repo.update_shot(
                project.id,
                shot.id,
                values={"status": ShotStatus.SUCCEEDED.value},
                updated_at=now,
            )
    return project.id


async def test_assemble_advances_revision_replays_idempotently_and_artifact_downloadable(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    client, factory, engine, tid, csrf = await _build_committed_web_client(monkeypatch, tmp_path)
    try:
        pid = await _seed_succeeded_multishot_project(factory, tid, tmp_path)
        headers = _csrf(csrf, f"asm-idem-{uuid4().hex[:8]}")

        r1 = await client.post(f"/api/v1/video-projects/{pid}/assemble", headers=headers, json={})
        assert r1.status_code == 202, f"got {r1.status_code}: {r1.text}"
        body1 = r1.json()
        assert body1["status"] == "running"

        # Same Idempotency-Key replay returns identical response, no extra outbox row.
        r2 = await client.post(f"/api/v1/video-projects/{pid}/assemble", headers=headers, json={})
        assert r2.status_code == 202
        assert r2.json() == body1

        async with factory() as s:
            bind_session_tenant(s, tid)
            proj = await VideoProjectRepository(s, tenant_id=tid).get(pid)
            assert proj is not None
            assert proj.status is VideoProjectStatus.RUNNING
            assert proj.current_step is not None
            assert proj.current_step.key is StepKey.ASSEMBLE_FINAL
            assert proj.revision >= 2

            asm_outbox = (
                await s.scalars(
                    select(VideoProjectOutboxEventRecord).where(
                        VideoProjectOutboxEventRecord.tenant_id == tid,
                        VideoProjectOutboxEventRecord.project_id == pid,
                        VideoProjectOutboxEventRecord.step_key == StepKey.ASSEMBLE_FINAL.value,
                    )
                )
            ).all()
            assert len(asm_outbox) == 1
            assert asm_outbox[0].project_revision == proj.revision
            # Either immediately nudged to 'published' or claimable now by the outbox publisher.
            if asm_outbox[0].delivery_state != "published":
                dispatched: list[tuple[str, UUID]] = []
                pub = await publish_pending_video_project_outbox(
                    s,
                    lambda task_name, project_id, _t, **_kw: dispatched.append((task_name, project_id)),
                    outbox_id=asm_outbox[0].id,
                    limit=1,
                )
                assert pub.published == 1
                assert any(p == pid for _, p in dispatched)

        # Simulate worker completing assemble_final -> artifact is downloadable.
        final_rel = f"tenants/{tid}/{pid}/final.mp4"
        final_path = tmp_path / final_rel
        final_path.parent.mkdir(parents=True, exist_ok=True)
        final_bytes = b"\x00\x00\x00\x18ftypmp42" + b"assembled-bytes"
        final_path.write_bytes(final_bytes)
        final_sha = hashlib.sha256(final_bytes).hexdigest()
        async with factory() as s, s.begin():
            bind_session_tenant(s, tid)
            repo = VideoProjectRepository(s, tenant_id=tid)
            cur = await repo.get_for_update(pid)
            assert cur is not None
            await repo.save(
                cur.complete_current_step(
                    {
                        "step": StepKey.ASSEMBLE_FINAL.value,
                        "data": {"storage_path": final_rel, "sha256": final_sha},
                    }
                )
            )

        art = await client.get(f"/api/v1/video-projects/{pid}/artifact")
        assert art.status_code == 200
        assert art.content == final_bytes
    finally:
        await client.aclose()
        await engine.dispose()


async def test_concurrent_assemble_allows_only_one_and_returns_409_for_other(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    client, factory, engine, tid, csrf = await _build_committed_web_client(monkeypatch, tmp_path)
    try:
        pid = await _seed_succeeded_multishot_project(factory, tid, tmp_path)
        r_a, r_b = await asyncio.gather(
            client.post(
                f"/api/v1/video-projects/{pid}/assemble",
                headers=_csrf(csrf, f"asm-c1-{uuid4().hex[:8]}"),
                json={},
            ),
            client.post(
                f"/api/v1/video-projects/{pid}/assemble",
                headers=_csrf(csrf, f"asm-c2-{uuid4().hex[:8]}"),
                json={},
            ),
        )
        statuses = sorted([r_a.status_code, r_b.status_code])
        assert statuses == [202, 409], f"expected [202, 409], got {statuses}: {r_a.text} | {r_b.text}"
        err_resp = r_a if r_a.status_code == 409 else r_b
        assert err_resp.json()["code"] != "DATABASE_UNAVAILABLE"
    finally:
        await client.aclose()
        await engine.dispose()


async def test_assemble_retry_after_failure_succeeds(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    client, factory, engine, tid, csrf = await _build_committed_web_client(monkeypatch, tmp_path)
    try:
        pid = await _seed_succeeded_multishot_project(factory, tid, tmp_path)
        r1 = await client.post(
            f"/api/v1/video-projects/{pid}/assemble",
            headers=_csrf(csrf, f"asm-f1-{uuid4().hex[:8]}"),
            json={},
        )
        assert r1.status_code == 202

        async with factory() as s, s.begin():
            bind_session_tenant(s, tid)
            repo = VideoProjectRepository(s, tenant_id=tid)
            cur = await repo.get_for_update(pid)
            assert cur is not None
            await repo.save(
                cur.fail_current_step(
                    error_code="MEDIA_ASSEMBLY_ERROR",
                    error_message="simulated ffmpeg crash",
                )
            )
            rev_after_fail = cur.revision + 1

        r2 = await client.post(
            f"/api/v1/video-projects/{pid}/assemble",
            headers=_csrf(csrf, f"asm-f2-{uuid4().hex[:8]}"),
            json={},
        )
        assert r2.status_code == 202, f"got {r2.status_code}: {r2.text}"

        async with factory() as s:
            bind_session_tenant(s, tid)
            cur = await VideoProjectRepository(s, tenant_id=tid).get(pid)
            assert cur is not None
            assert cur.status is VideoProjectStatus.RUNNING
            assert cur.revision > rev_after_fail
    finally:
        await client.aclose()
        await engine.dispose()


async def test_unhandled_integrity_error_maps_to_409_not_503() -> None:
    from fastapi import FastAPI
    from sqlalchemy.exc import SQLAlchemyError

    from app import main as main_mod

    app = create_app()
    # Verify IntegrityError is registered separately from SQLAlchemyError on the real app.
    assert IntegrityError in app.exception_handlers, (
        "Expected dedicated IntegrityError exception handler registered on FastAPI app"
    )
    probe_app = FastAPI()
    probe_app.add_exception_handler(SQLAlchemyError, main_mod.database_unavailable_handler)  # type: ignore[arg-type]
    probe_app.add_exception_handler(IntegrityError, app.exception_handlers[IntegrityError])

    @probe_app.get("/_test/integrity-error")
    async def _boom() -> dict[str, str]:
        raise IntegrityError("INSERT ...", {}, Exception("duplicate key uq_test"))

    async with AsyncClient(
        transport=ASGITransport(app=probe_app, raise_app_exceptions=False),
        base_url="http://test",
    ) as client:
        resp = await client.get("/_test/integrity-error")
    assert resp.status_code == 409, f"expected 409, got {resp.status_code}: {resp.text}"
    assert resp.json()["code"] != "DATABASE_UNAVAILABLE"
