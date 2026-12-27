"""Integration tests for B4 credits API, concurrency, waivers, anti-abuse, and secret scan."""

from __future__ import annotations

import asyncio
import logging
import os
import zipfile
from uuid import UUID, uuid4

import pytest
from cryptography.fernet import Fernet
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.adapters.crypto.fernet_cipher import FernetCredentialCipher
from app.adapters.db.platform_credential_repository import PlatformCredentialRepository
from app.adapters.db.points_ledger_models import CreditWaiverEntryRecord
from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.provider_credential_repository import ProviderCredentialRepository
from app.adapters.db.tenant_guard import tenant_scope
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.api.web_auth import WEB_SESSION_COOKIE_NAME
from app.application.platform_credentials import PlatformCredentialService
from app.application.points_ledger import PointsLedgerService
from app.application.provider_credentials import ProviderCredentialService
from app.application.studio_credits import estimate_studio_credits_with_balance
from app.application.video_project_journal import DbVideoProjectStepJournal
from app.application.video_projects import VideoProjectRunner
from app.domain.providers.credentials import ProviderKey
from app.domain.video.budget import BudgetLimits
from app.domain.video.consistency import resolve_provider_duration
from app.domain.video.projects import (
    VideoProject,
    VideoProjectStatus,
    VideoProjectStep,
    VideoStepStatus,
)
from app.domain.video.scenes import GateKey, SceneKey, StepKey
from app.ports.points_ledger import LedgerUnavailableError
from app.ports.video_project_journal import JournalSubmitBlocked
from app.settings import settings
from tests.helpers.local_oidc import LocalTestWebOidcProvider

HTTPS_ORIGIN = "https://studio.test.local"


async def _seed_tenant(factory: async_sessionmaker[AsyncSession], tid: UUID, limit: int) -> None:
    async with factory() as session, session.begin():
        await session.execute(
            text(
                "INSERT INTO tenants (id, kind, name, status) "
                "VALUES (:id, 'personal', :name, 'active') ON CONFLICT DO NOTHING"
            ),
            {"id": tid, "name": f"b4-{str(tid)[:8]}"},
        )
        with tenant_scope(tid):
            await PointsLedgerRepository(session, tenant_id=tid).set_tenant_synthetic_credit_limit(
                limit
            )


def _valid_brief(*, aspect_ratio: str = "9:16") -> dict[str, object]:
    return {
        "product_name": "Demo",
        "selling_points": ["ok"],
        "duration_seconds": 15,
        "usage_scene": "daily",
        "tone": "warm",
        "aspect_ratio": aspect_ratio,
    }


async def _seed_sell_project(
    factory: async_sessionmaker[AsyncSession],
    tid: UUID,
    *,
    sell_version: str = "sell-provisional-v1",
) -> VideoProject:
    project = VideoProject.create(
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title=f"B4 Sell {uuid4().hex[:6]}",
        brief=_valid_brief(),
        sell_price_card_version=sell_version,
    )
    async with factory() as session, session.begin():
        with tenant_scope(tid):
            await VideoProjectRepository(session, tenant_id=tid).add(project)
    return project


async def _login_web_user(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    *,
    label: str = "b4",
    role: str = "owner",
    credit_limit: int = 2000,
) -> tuple[object, UUID, str, str]:
    from collections.abc import AsyncIterator
    from urllib.parse import parse_qs, urlsplit

    from pydantic import SecretStr

    from app.adapters.db.session import get_db_session
    from app.adapters.identity.rate_limiter import InMemoryProvisioningRateLimiter
    from app.adapters.identity.web_rate_limiter import InMemoryWebAuthRateLimiter
    from app.main import create_app

    provider = LocalTestWebOidcProvider()
    parsed_redirect = urlsplit(provider.redirect_uri)
    origin = f"{parsed_redirect.scheme}://{parsed_redirect.netloc}"
    monkeypatch.setattr(settings, "environment", "test")
    monkeypatch.setattr(settings, "break_glass_access_enabled", False)
    monkeypatch.setattr(settings, "web_ticket_auth_enabled", False)
    monkeypatch.setattr(settings, "sage_web_auth_enabled", True)
    monkeypatch.setattr(settings, "sage_web_oidc_public_client", False)
    monkeypatch.setattr(settings, "sage_web_oidc_issuer", provider.issuer)
    monkeypatch.setattr(settings, "sage_web_oidc_auth_endpoint", provider.auth_endpoint)
    monkeypatch.setattr(settings, "sage_web_oidc_token_endpoint", provider.token_endpoint)
    monkeypatch.setattr(settings, "sage_web_oidc_jwks_uri", provider.jwks_uri)
    monkeypatch.setattr(settings, "sage_web_oidc_client_id", provider.client_id)
    monkeypatch.setattr(
        settings, "sage_web_oidc_client_secret", SecretStr(provider.client_secret)
    )
    monkeypatch.setattr(settings, "sage_web_oidc_audience", provider.audience)
    monkeypatch.setattr(settings, "sage_web_oidc_redirect_uri", provider.redirect_uri)
    monkeypatch.setattr(settings, "web_allowed_origins", origin)
    monkeypatch.setattr(
        settings, "web_session_secret", SecretStr("b4-test-web-session-secret-0123456789abcdef")
    )
    monkeypatch.setattr(settings, "web_session_secret_previous", None)
    monkeypatch.setattr(
        settings, "identity_hash_key", SecretStr("b4-test-identity-hash-key-0123456789abcdef")
    )
    monkeypatch.setattr(
        settings,
        "resource_ticket_secret",
        SecretStr("b4-test-resource-ticket-secret-0123456789abcdef"),
    )

    factory = async_sessionmaker(
        bind=db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    app = create_app()
    app.state.web_jwks_client = provider.build_jwks_client()
    app.state.web_oidc_token_client = provider.build_token_client()
    app.state.provisioning_rate_limiter = InMemoryProvisioningRateLimiter()
    app.state.web_auth_rate_limiter = InMemoryWebAuthRateLimiter()

    async def override_session() -> AsyncIterator[AsyncSession]:
        async with factory() as request_session:
            yield request_session

    app.dependency_overrides[get_db_session] = override_session

    sub = f"{label}-{uuid4().hex[:8]}"
    async with AsyncClient(transport=ASGITransport(app=app), base_url=origin) as client:
        login = await client.get("/api/v1/auth/login", follow_redirects=False)
        assert login.status_code == 302
        qs = parse_qs(urlsplit(login.headers["location"]).query)
        code = provider.authorize(
            sub=sub,
            email=f"{sub}@example.com",
            name="B4 Test",
            nonce=qs["nonce"][0],
            code_challenge=qs["code_challenge"][0],
        )
        cb = await client.get(
            "/api/v1/auth/callback",
            params={"code": code, "state": qs["state"][0]},
            follow_redirects=False,
        )
        assert cb.status_code == 302
        sid = cb.cookies[WEB_SESSION_COOKIE_NAME]
        csrf_resp = await client.get(
            "/api/v1/auth/csrf", cookies={WEB_SESSION_COOKIE_NAME: sid}
        )
        assert csrf_resp.status_code == 200
        csrf = csrf_resp.json()["csrf_token"]
        me_resp = await client.get(
            "/api/v1/auth/session", cookies={WEB_SESSION_COOKIE_NAME: sid}
        )
        assert me_resp.status_code == 200
        tid = UUID(me_resp.json()["active_tenant"]["tenant_id"])

    global HTTPS_ORIGIN
    HTTPS_ORIGIN = origin

    with tenant_scope(tid):
        await PointsLedgerRepository(db_session, tenant_id=tid).set_tenant_synthetic_credit_limit(
            credit_limit
        )
    if role != "owner":
        await db_session.execute(
            text(
                "UPDATE tenant_memberships SET role = :role WHERE tenant_id = :tid"
            ),
            {"role": role, "tid": tid},
        )
    await db_session.flush()
    return app, tid, sid, csrf


def _csrf_headers(csrf: str, idem: str | None = None) -> dict[str, str]:
    headers = {"Origin": HTTPS_ORIGIN, "X-CSRF-Token": csrf}
    if idem:
        headers["Idempotency-Key"] = idem
    return headers


async def test_concurrent_race_for_last_balance_never_overspends() -> None:
    db_url = os.environ["SV_CONCURRENCY_TEST_DATABASE_URL"]
    engine = create_async_engine(db_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    tid = uuid4()
    try:
        # One 4s standard shot costs 100 sell credits; give tenant exactly 100 credits.
        await _seed_tenant(factory, tid, 100)
        projects = [await _seed_sell_project(factory, tid) for _ in range(8)]
        barrier = asyncio.Barrier(8)

        async def _try_reserve(proj: VideoProject) -> str:
            await barrier.wait()
            with tenant_scope(tid):
                journal = DbVideoProjectStepJournal(factory, tenant_id=tid)
                try:
                    await journal.reserve_video_submit(
                        proj.id,
                        "seedance_clips",
                        input_digest=uuid4().hex + uuid4().hex,
                        idempotency_key=f"b4-race-{proj.id.hex[:16]}",
                        provider="fake",
                        model="minimax-video-h3",
                        duration_seconds=4.0,
                        resolution="768P",
                        limits=BudgetLimits(max_credits=5000),
                    )
                    return "ok"
                except JournalSubmitBlocked as exc:
                    return exc.code

        results = await asyncio.gather(*(_try_reserve(p) for p in projects))
        assert results.count("ok") == 1, f"Expected exactly 1 success, got {results}"
        assert results.count("INSUFFICIENT_CREDITS") == 7
    finally:
        await engine.dispose()


async def test_tech_review_waiver_daily_cap_and_subjective_reject_not_waived(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "credits_daily_waiver_project_limit", 3)
    tid = uuid4()
    await db_session.execute(
        text(
            "INSERT INTO tenants (id, kind, name, status) "
            "VALUES (:id, 'personal', 'waiver-cap', 'active')"
        ),
        {"id": tid},
    )
    await db_session.flush()

    with tenant_scope(tid):
        repo = PointsLedgerRepository(db_session, tenant_id=tid)
        await repo.set_tenant_synthetic_credit_limit(2000)
        svc = PointsLedgerService(
            db_session,
            tenant_id=tid,
            sell_price_card_version="sell-provisional-v1",
        )

        # Create 4 projects that each settle 100 sell credits then fail tech review.
        project_ids: list[UUID] = []
        for idx in range(4):
            proj = VideoProject.create(
                scene=SceneKey.S1_PRODUCT_DIRECT,
                title=f"Waiver #{idx+1}",
                brief=_valid_brief(),
                sell_price_card_version="sell-provisional-v1",
            )
            await VideoProjectRepository(db_session, tenant_id=tid).add(proj)
            project_ids.append(proj.id)
            rid = uuid4()
            await svc.reserve_sell(
                reservation_id=rid,
                idempotency_key=f"waive-proj-{idx}",
                scope_type="video_project",
                operation="video",
                provider="fake",
                model="minimax-video-h3",
                units={"seconds": 4.0},
                resolution="768P",
                project_id=proj.id,
                step_key="seedance_clips",
            )
            await svc.settle(reservation_id=rid, actual_units={"seconds": 4.0})

        # First 3 projects are waived -> available balance restored!
        for idx in range(3):
            res = await svc.waive_unqualified_project_charges(
                project_ids[idx],
                reason_code="WAIVER_TECH_REVIEW_FAILED",
            )
            assert res.waived_count == 1
            assert res.frozen_daily_cap_count == 0

        # 4th project exceeds daily cap (3/day) -> frozen_daily_cap (NOT waived, NOT net settled)!
        res4 = await svc.waive_unqualified_project_charges(
            project_ids[3],
            reason_code="WAIVER_TECH_REVIEW_FAILED",
        )
        assert res4.waived_count == 0
        assert res4.frozen_daily_cap_count == 1

        bal = await repo.get_tenant_balance_breakdown(default_limit=0)
        assert bal.available_credits == 1900
        assert bal.reconciling_credits == 100

        # Subjective final-gate rejection MUST NOT waive settled credits (anti-abuse Q2).
        rej_proj = VideoProject.create(
            scene=SceneKey.S1_PRODUCT_DIRECT,
            title="Subjective Reject",
            brief=_valid_brief(),
            sell_price_card_version="sell-provisional-v1",
        )
        rej_proj = VideoProject(
            id=rej_proj.id,
            scene=rej_proj.scene,
            title=rej_proj.title,
            brief=rej_proj.brief,
            status=VideoProjectStatus.AWAITING_APPROVAL,
            steps=(
                VideoProjectStep(
                    key=StepKey.ASSEMBLE_FINAL,
                    label="合成成片",
                    gate_after=GateKey.FINAL,
                    status=VideoStepStatus.COMPLETED,
                ),
            ),
            current_step_index=0,
            revision=2,
            created_at=rej_proj.created_at,
            updated_at=rej_proj.updated_at,
            sell_price_card_version="sell-provisional-v1",
        )
        await VideoProjectRepository(db_session, tenant_id=tid).add(rej_proj)
        rej_rid = uuid4()
        await svc.reserve_sell(
            reservation_id=rej_rid,
            idempotency_key="subj-reject-1",
            scope_type="video_project",
            operation="video",
            provider="fake",
            model="minimax-video-h3",
            units={"seconds": 4.0},
            resolution="768P",
            project_id=rej_proj.id,
            step_key="seedance_clips",
        )
        await svc.settle(reservation_id=rej_rid, actual_units={"seconds": 4.0})
        await VideoProjectRunner(db_session).decide_gate(
            rej_proj.id, decision="rejected", rationale="not to my taste"
        )
        # No waiver row created for rejected gate -> available balance reduced by 100!
        bal_after_reject = await repo.get_tenant_balance_breakdown(default_limit=0)
        assert bal_after_reject.available_credits == 1800
        rej_waiver = await repo.get_waiver_by_reservation(rej_rid)
        assert rej_waiver is None

        waivers = list(
            await db_session.scalars(
                select(CreditWaiverEntryRecord).where(
                    CreditWaiverEntryRecord.tenant_id == tid
                )
            )
        )
        assert sum(1 for w in waivers if w.waiver_status == "waived") == 3
        assert sum(1 for w in waivers if w.waiver_status == "frozen_daily_cap") == 1


async def test_platform_credential_db_overrides_env_and_tenant_disabled_falls_back(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    enc_key = Fernet.generate_key().decode()
    cipher = FernetCredentialCipher(enc_key)
    tid = uuid4()
    await db_session.execute(
        text(
            "INSERT INTO tenants (id, kind, name, status) "
            "VALUES (:id, 'personal', 'plat-prio', 'active')"
        ),
        {"id": tid},
    )
    await db_session.flush()

    monkeypatch.setattr(
        "app.application.platform_credentials._read_redis_override_sync",
        lambda *_a, **_kw: "true",
    )
    monkeypatch.setattr(settings, "platform_managed_credentials_enabled", True)
    monkeypatch.setattr(
        settings, "platform_managed_tokenhub_api_key", "sk-env-plat-sample-1111"
    )

    plat_repo = PlatformCredentialRepository(db_session)
    plat_svc = PlatformCredentialService(
        db_session,
        cipher=cipher,
        environment={},
        cfg=settings,
    )

    with tenant_scope(tid):
        await ProviderCredentialRepository(db_session).upsert(
            provider_key="tokenhub",
            base_url="https://tenant.example/v1",
            model="minimax-video-h3",
            encrypted_api_key=cipher.encrypt("sk-tenant-disabled-9999"),
            key_last4="9999",
            enabled=False,
        )
        cred_svc = ProviderCredentialService(
            db_session,
            cipher=cipher,
            environment={},
            platform_service=plat_svc,
        )
        resolved_env = await cred_svc.resolve(ProviderKey.TOKENHUB, allow_managed_fallback=True)
        assert resolved_env is not None
        assert resolved_env.api_key == "sk-env-plat-sample-1111"
        assert resolved_env.source == "platform_managed"

        await plat_repo.upsert(
            provider_key="tokenhub",
            base_url="https://plat-db.example/v1",
            model="minimax-video-h3",
            encrypted_api_key=cipher.encrypt("sk-db-plat-sample-2222"),
            enabled=True,
        )
        resolved_db = await cred_svc.resolve(ProviderKey.TOKENHUB, allow_managed_fallback=True)
        assert resolved_db is not None
        assert resolved_db.api_key == "sk-db-plat-sample-2222"
        assert resolved_db.source == "platform_managed"

        await plat_repo.upsert(
            provider_key="tokenhub",
            base_url="https://plat-db.example/v1",
            model="minimax-video-h3",
            encrypted_api_key=cipher.encrypt("sk-db-plat-sample-2222"),
            enabled=False,
        )
        assert await cred_svc.resolve(ProviderKey.TOKENHUB, allow_managed_fallback=True) is None

        views = await cred_svc.list_settings()
        tokenhub_view = next(v for v in views if v.provider_key == "tokenhub")
        assert "1111" not in (tokenhub_view.masked_key or "")
        assert "2222" not in (tokenhub_view.masked_key or "")


async def test_credits_api_mixed_duration_parity_waiver_download_block_and_secret_scan(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret_sample = "sk-b4-canary-secret-value-XYZ98765"
    secret_last4 = secret_sample[-4:]
    monkeypatch.setattr(settings, "platform_managed_credentials_enabled", True)
    monkeypatch.setattr(settings, "platform_managed_tokenhub_api_key", secret_sample)
    monkeypatch.setattr(
        "app.application.platform_credentials._read_redis_override_sync",
        lambda *_a, **_kw: "true",
    )

    app, tid, sid, csrf = await _login_web_user(
        db_session, monkeypatch, label="b4api", credit_limit=2000
    )
    cookies = {WEB_SESSION_COOKIE_NAME: sid}

    # Mixed durations [2, 3, 5, 5] -> minimax-video-h3 rounds to [4, 4, 5, 5] = 18s = 450 + 16 VO = 466
    expected_video = sum(
        int(resolve_provider_duration("minimax-video-h3", float(d))) * 25
        for d in (2, 3, 5, 5)
    )
    expected_total = expected_video + 4 * 4
    assert expected_total == 466

    # Seed a legacy unpriced project + a waived project (for download block & ledger projection)
    with tenant_scope(tid):
        legacy_proj = VideoProject.create(
            scene=SceneKey.S1_PRODUCT_DIRECT,
            title="Legacy Pre-Ledger",
            brief=_valid_brief(),
        )
        await VideoProjectRepository(db_session, tenant_id=tid).add(legacy_proj)

        waived_proj = VideoProject.create(
            scene=SceneKey.S1_PRODUCT_DIRECT,
            title="Tech Failed Waived",
            brief=_valid_brief(),
            sell_price_card_version="sell-provisional-v1",
        )
        await VideoProjectRepository(db_session, tenant_id=tid).add(waived_proj)
        lsvc = PointsLedgerService(
            db_session, tenant_id=tid, sell_price_card_version="sell-provisional-v1"
        )
        rid = uuid4()
        await lsvc.reserve_sell(
            reservation_id=rid,
            idempotency_key="waived-dl-block",
            scope_type="video_project",
            operation="video",
            provider="fake",
            model="minimax-video-h3",
            units={"seconds": 4.0},
            resolution="768P",
            project_id=waived_proj.id,
            step_key="seedance_clips",
        )
        await lsvc.settle(reservation_id=rid, actual_units={"seconds": 4.0})
        await lsvc.waive_unqualified_project_charges(
            waived_proj.id, reason_code="WAIVER_TECH_REVIEW_FAILED"
        )

    with caplog.at_level(logging.DEBUG):
        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:  # type: ignore[arg-type]
            # 1. Estimate with mixed durations == exact sell reserve total + live balance
            est = await client.post(
                "/api/v1/credits/estimate",
                cookies=cookies,
                headers=_csrf_headers(csrf),
                json={
                    "target_duration_seconds": 15,
                    "aspect_ratio": "9:16",
                    "shot_count": 4,
                    "quality_tier": "standard",
                    "include_voiceover": True,
                    "shot_durations": [2, 3, 5, 5],
                },
            )
            assert est.status_code == 200
            eb = est.json()
            assert eb["estimated_credits"] == expected_total
            assert eb["provisional"] is True
            assert eb["available_credits"] == 2000
            assert eb["sufficient_balance"] is True
            assert secret_sample not in est.text and secret_last4 not in est.text

            # 2. Balance endpoint
            bal = await client.get("/api/v1/credits/balance", cookies=cookies)
            assert bal.status_code == 200
            bb = bal.json()
            assert bb["available_credits"] == 2000
            assert bb["reserved_credits"] == 0
            assert bb["reconciling_credits"] == 0
            assert "0.1" in bb["unit_note"]
            assert secret_sample not in bal.text and secret_last4 not in bal.text

            # 3. Projects usage (legacy unpriced preserved without recalculation)
            usage = await client.get("/api/v1/credits/projects-usage", cookies=cookies)
            assert usage.status_code == 200
            by_title = {i["project_title"]: i for i in usage.json()["items"]}
            assert by_title["Legacy Pre-Ledger"]["is_legacy_unpriced"] is True
            assert by_title["Legacy Pre-Ledger"]["price_card_version"] is None
            assert by_title["Tech Failed Waived"]["credits_settled"] == 0
            assert by_title["Tech Failed Waived"]["credits_released"] == 100
            assert secret_sample not in usage.text and secret_last4 not in usage.text

            # 4. Ledger projects waiver as entry_type='release' and hides internal cost fields
            ledger_resp = await client.get(
                "/api/v1/credits/ledger",
                cookies=cookies,
                params={"project_id": str(waived_proj.id), "entry_type": "release"},
            )
            assert ledger_resp.status_code == 200
            litems = ledger_resp.json()["items"]
            assert len(litems) == 1
            assert litems[0]["entry_type"] == "release"
            assert litems[0]["reason_code"] == "WAIVER_TECH_REVIEW_FAILED"
            assert "estimated_cost_cny" not in ledger_resp.text
            assert secret_sample not in ledger_resp.text and secret_last4 not in ledger_resp.text

            # 5. Waived artifact blocked across ALL download routes:
            #    - /artifact returns 409 ARTIFACT_WAIVED_NOT_DELIVERABLE on web session
            dl_art = await client.get(
                f"/api/v1/video-projects/{waived_proj.id}/artifact", cookies=cookies
            )
            assert dl_art.status_code == 409, f"/artifact returned {dl_art.status_code}: {dl_art.text}"
            assert dl_art.json()["code"] == "ARTIFACT_WAIVED_NOT_DELIVERABLE"
            #    - /review/bundle and /review/sagepack are Bearer-only (403 CHANNEL_NOT_ALLOWED on web)
            for dl_path in (
                f"/api/v1/video-projects/{waived_proj.id}/review/bundle",
                f"/api/v1/video-projects/{waived_proj.id}/review/sagepack",
            ):
                dl = await client.get(dl_path, cookies=cookies)
                assert dl.status_code == 403, f"{dl_path} returned {dl.status_code}: {dl.text}"
                assert dl.json()["code"] == "CHANNEL_NOT_ALLOWED"
            #    - AND on the handler/Desktop channel itself, both strictly raise 409 ARTIFACT_WAIVED_NOT_DELIVERABLE
            from app.api.problems import ApiProblem
            from app.api.routes.sagepack import download_project_review_sagepack
            from app.api.routes.video_projects import download_project_review_bundle

            with tenant_scope(tid):
                with pytest.raises(ApiProblem) as bundle_exc:
                    await download_project_review_bundle(waived_proj.id, db_session)
                assert bundle_exc.value.status == 409
                assert bundle_exc.value.code == "ARTIFACT_WAIVED_NOT_DELIVERABLE"

                with pytest.raises(ApiProblem) as sagepack_exc:
                    await download_project_review_sagepack(waived_proj.id, db_session)
                assert sagepack_exc.value.status == 409
                assert sagepack_exc.value.code == "ARTIFACT_WAIVED_NOT_DELIVERABLE"

            # 6. Studio detail hides final_video_url when waived
            detail = await client.get(
                f"/api/v1/studio/video-projects/{waived_proj.id}", cookies=cookies
            )
            assert detail.status_code == 200
            assert detail.json()["final_video_url"] is None
            assert detail.json()["delivery_envelope_ready"] is False
            assert secret_sample not in detail.text and secret_last4 not in detail.text

            # 7. Estimate degrades balance fields to None when external ledger port is unavailable
            class _DownPort:
                adapter_kind = "down"

                async def get_balance(self, **kwargs: object) -> object:
                    raise LedgerUnavailableError("down")

                async def reserve(self, request: object) -> object:
                    raise LedgerUnavailableError("down")

                async def settle(self, request: object) -> object:
                    raise LedgerUnavailableError("down")

                async def release(self, request: object) -> object:
                    raise LedgerUnavailableError("down")

            degraded = await estimate_studio_credits_with_balance(
                db_session,
                tenant_id=tid,
                target_duration_seconds=15,
                aspect_ratio="9:16",
                shot_count=4,
                quality_tier="standard",
                include_voiceover=True,
                shot_durations=[2, 3, 5, 5],
                ledger_port=_DownPort(),
            )
            assert degraded.estimated_credits == expected_total
            assert degraded.available_credits is None
            assert degraded.sufficient_balance is None

    # 8. Scan logs for secret sample
    log_text = "\n".join(rec.getMessage() for rec in caplog.records)
    assert secret_sample not in log_text
    assert secret_last4 not in log_text

    # 9. Verify diagnostic bundle redacts platform secret completely
    from app.application.diagnostics import DiagnosticBundleService

    with tenant_scope(tid):
        zip_path = await DiagnosticBundleService(
            db_session, settings, readiness_cache=None
        ).export_zip(tenant_id=tid)
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            for name in zf.namelist():
                raw = zf.read(name).decode("utf-8", errors="replace")
                assert secret_sample not in raw, f"Secret leaked in diagnostic {name}"
                assert secret_last4 not in raw, f"Last4 leaked in diagnostic {name}"
    finally:
        if zip_path.exists():
            zip_path.unlink()


async def test_estimate_matches_actual_journal_reserves_mixed_durations_and_budget_override(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Acceptance #7 end-to-end: estimate == sum of actual reserved sell credits + budget override."""
    from app.application.budget_overrides import apply_budget_override
    from app.domain.video.projects import FactBindingMode

    app, _tid, sid, csrf = await _login_web_user(
        db_session, monkeypatch, label="b4est", credit_limit=5000
    )
    cookies = {WEB_SESSION_COOKIE_NAME: sid}
    shot_durations = [2, 3, 5, 5]
    aspect_ratio = "16:9"

    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:  # type: ignore[arg-type]
        est = await client.post(
            "/api/v1/credits/estimate",
            cookies=cookies,
            headers=_csrf_headers(csrf),
            json={
                "target_duration_seconds": 15,
                "aspect_ratio": aspect_ratio,
                "shot_count": len(shot_durations),
                "quality_tier": "standard",
                "include_voiceover": True,
                "shot_durations": shot_durations,
            },
        )
        assert est.status_code == 200
        estimated_credits = est.json()["estimated_credits"]

    db_url = os.environ["SV_CONCURRENCY_TEST_DATABASE_URL"]
    engine = create_async_engine(db_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    journal_tid = uuid4()
    try:
        # Use a fresh committed tenant so independent journal connections never wait on db_session's savepoint lock.
        await _seed_tenant(factory, journal_tid, 5000)
        proj = VideoProject.create(
            scene=SceneKey.S1_PRODUCT_DIRECT,
            title="Mixed Duration Parity",
            brief=_valid_brief(aspect_ratio=aspect_ratio),
            fact_binding_mode=FactBindingMode.EXEMPT,
            target_duration_seconds=15,
            context_pointers={"tenant_id": str(journal_tid), "b5_marker": "initial"},
            sell_price_card_version="sell-provisional-v1",
        )
        async with factory() as session, session.begin():
            with tenant_scope(journal_tid):
                await VideoProjectRepository(session, tenant_id=journal_tid).add(proj)
                persisted = await VideoProjectRepository(session, tenant_id=journal_tid).get(proj.id)
                assert persisted is not None
                assert persisted.sell_price_card_version == "sell-provisional-v1"
                assert persisted.context_pointers.get("b5_marker") == "initial"

        reserved_total = 0
        limits = BudgetLimits(
            max_video_seconds=60.0,
            max_credits=5000,
            max_paid_submits=20,
            max_tts_characters=5000,
        )
        with tenant_scope(journal_tid):
            journal = DbVideoProjectStepJournal(factory, tenant_id=journal_tid)
            for idx, req_dur in enumerate(shot_durations):
                provider_dur = resolve_provider_duration("minimax-video-h3", float(req_dur))
                res_v = await journal.reserve_video_submit(
                    proj.id,
                    f"seedance_clip_{idx}",
                    input_digest=uuid4().hex + uuid4().hex,
                    idempotency_key=f"b4-parity-v-{idx}-{proj.id.hex[:8]}",
                    provider="fake",
                    model="minimax-video-h3",
                    duration_seconds=float(provider_dur),
                    resolution="768P",
                    limits=limits,
                )
                assert res_v.kind == "proceed"
                reserved_total += res_v.credits_reserved or 0

                res_t = await journal.reserve_tts_submit(
                    proj.id,
                    f"voiceover_{idx}",
                    input_digest=uuid4().hex + uuid4().hex,
                    idempotency_key=f"b4-parity-t-{idx}-{proj.id.hex[:8]}",
                    provider="fake",
                    model="tts-l1-v3",
                    tts_characters=30,
                    limits=limits,
                )
                assert res_t.kind == "proceed"
                reserved_total += res_t.credits_reserved or 0

        assert reserved_total == estimated_credits, (
            f"Estimate {estimated_credits} != actual reserved {reserved_total}"
        )

        # Budget override must compute estimated_additional_credits from sell price card
        async with factory() as session, session.begin():
            with tenant_scope(journal_tid):
                override = await apply_budget_override(
                    session,
                    project_id=proj.id,
                    confirmed=True,
                    additional_video_seconds=4.0,
                    additional_credits=0,
                    additional_paid_submits=0,
                    reason="add 4s shot",
                    confirmed_by_user_id="owner-test",
                    confirmed_by_role="owner",
                    idempotency_key=f"b4-ovr-{proj.id.hex[:8]}",
                    operator_base_limits=BudgetLimits(
                        max_video_seconds=60.0, max_credits=5000, max_paid_submits=20
                    ),
                )
                assert override.estimated_additional_credits == 100
    finally:
        await engine.dispose()


async def test_tts_too_long_and_confirm_charged_failed_shot_waivers() -> None:
    """Q2: TTS_AUDIO_TOO_LONG and confirm_charged failed shots waive seller charges."""
    from datetime import UTC, datetime

    from app.adapters.db.video_shot_models import (
        VideoProjectShotRecord,
        VideoProjectShotVersionRecord,
    )
    from app.application.video_project_reconciliation import (
        ReconciliationCommand,
        VideoProjectReconciliationService,
    )

    db_url = os.environ["SV_CONCURRENCY_TEST_DATABASE_URL"]
    engine = create_async_engine(db_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    tid = uuid4()
    try:
        await _seed_tenant(factory, tid, 1000)
        proj = await _seed_sell_project(factory, tid)
        shot_id = uuid4()
        shot_version_id = uuid4()
        now = datetime.now(UTC)
        async with factory() as session, session.begin():
            with tenant_scope(tid):
                session.add(
                    VideoProjectShotRecord(
                        id=shot_id,
                        project_id=proj.id,
                        position=1,
                        visual_prompt="product hero shot",
                        voiceover_text="hello world",
                        caption_text="",
                        duration_seconds=4,
                        status="reconciling",
                        current_version_number=1,
                        created_at=now,
                        updated_at=now,
                    )
                )
                await session.flush()
                session.add(
                    VideoProjectShotVersionRecord(
                        id=shot_version_id,
                        shot_id=shot_id,
                        project_id=proj.id,
                        version_number=1,
                        prompt_snapshot="product hero shot",
                        voiceover_snapshot="hello world",
                        caption_snapshot="",
                        duration_seconds=4,
                        input_digest=uuid4().hex + uuid4().hex,
                        idempotency_key=f"b4-shot-ver-{shot_version_id.hex[:12]}",
                        status="reconciling",
                        created_at=now,
                        updated_at=now,
                    )
                )
                await session.flush()

        limits = BudgetLimits(
            max_video_seconds=60.0,
            max_credits=1000,
            max_paid_submits=10,
            max_tts_characters=5000,
        )
        with tenant_scope(tid):
            journal = DbVideoProjectStepJournal(factory, tenant_id=tid)
            # 1. TTS_AUDIO_TOO_LONG -> settle real cost + waive seller charge
            tts_res = await journal.reserve_tts_submit(
                proj.id,
                "voiceover_1",
                input_digest=uuid4().hex + uuid4().hex,
                idempotency_key=f"b4-tts-long-{proj.id.hex[:8]}",
                provider="fake",
                model="tts-l1-v3",
                tts_characters=40,
                limits=limits,
            )
            assert tts_res.kind == "proceed" and tts_res.attempt_id is not None
            await journal.mark_submit_failed_after_accept(
                tts_res.attempt_id,
                error_code="TTS_AUDIO_TOO_LONG",
                error_detail="audio exceeded slot",
                settle_instead_of_release=True,
                actual_units={"characters": 40},
            )

            # 2. Failed shot confirmed charged via reconciliation -> settle + waive seller charge
            vid_res = await journal.reserve_video_submit(
                proj.id,
                "seedance_clips",
                input_digest=uuid4().hex + uuid4().hex,
                idempotency_key=f"b4-rec-v-{proj.id.hex[:8]}",
                provider="fake",
                model="minimax-video-h3",
                duration_seconds=4.0,
                resolution="768P",
                limits=limits,
                shot_id=shot_id,
                shot_version_id=shot_version_id,
            )
            assert vid_res.kind == "proceed" and vid_res.attempt_id is not None
            await journal.mark_submit_unreconciled(
                vid_res.attempt_id,
                error_code="PROVIDER_TIMEOUT",
                error_detail="timeout awaiting provider receipt",
            )

        async with factory() as session, session.begin():
            with tenant_scope(tid):
                rec_svc = VideoProjectReconciliationService(session)
                await rec_svc.reconcile(
                    proj.id,
                    ReconciliationCommand(
                        resolution="confirm_charged",
                        operator="ops-test",
                        evidence="provider billed task",
                        attempt_id=vid_res.attempt_id,
                        idempotency_key=f"b4-reconcile-{vid_res.attempt_id.hex[:8]}",
                    ),
                )
                repo = PointsLedgerRepository(session, tenant_id=tid)
                tts_waiver = await repo.get_waiver_by_reservation(tts_res.attempt_id)
                vid_waiver = await repo.get_waiver_by_reservation(vid_res.attempt_id)
                assert tts_waiver is not None
                assert tts_waiver.waiver_status == "waived"
                assert tts_waiver.waiver_reason_code == "WAIVER_TTS_TOO_LONG"
                assert vid_waiver is not None
                assert vid_waiver.waiver_status == "waived"
                assert vid_waiver.waiver_reason_code == "WAIVER_RECONCILED_FAILED"
                bal = await repo.get_tenant_balance_breakdown(default_limit=0)
                assert bal.available_credits == 1000
    finally:
        await engine.dispose()


async def test_worker_redis_override_failure_fails_closed_platform_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Q6 ③: Worker surfaces PLATFORM_CREDENTIALS_DISABLED when Redis kill-switch fails."""
    import redis as redis_mod

    from app.application.platform_credentials import PLATFORM_CREDENTIALS_DISABLED_CODE
    from app.worker.tasks import _run_video_project_step

    monkeypatch.setattr(settings, "platform_managed_credentials_enabled", True)
    monkeypatch.setattr(settings, "platform_managed_tokenhub_api_key", "sk-plat-sample")

    def _boom(*_args: object, **_kwargs: object) -> str | None:
        raise redis_mod.ConnectionError("redis down")

    monkeypatch.setattr(
        "app.application.platform_credentials._read_redis_override_sync",
        _boom,
    )

    db_url = os.environ["SV_CONCURRENCY_TEST_DATABASE_URL"]
    monkeypatch.setattr(settings, "database_url", db_url)
    engine = create_async_engine(db_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    tid = uuid4()
    try:
        await _seed_tenant(factory, tid, 1000)
        proj = VideoProject.create(
            scene=SceneKey.S1_PRODUCT_DIRECT,
            title="Redis Down Test",
            brief=_valid_brief(),
            sell_price_card_version="sell-provisional-v1",
        )
        proj = proj.start_current_step()
        async with factory() as session, session.begin():
            with tenant_scope(tid):
                await VideoProjectRepository(session, tenant_id=tid).add(proj)

        with tenant_scope(tid):
            await _run_video_project_step(proj.id)

        async with factory() as session:
            with tenant_scope(tid):
                reloaded = await VideoProjectRepository(session, tenant_id=tid).get(proj.id)
                assert reloaded is not None
                assert reloaded.current_step is not None
                assert reloaded.current_step.error_code == PLATFORM_CREDENTIALS_DISABLED_CODE
    finally:
        await engine.dispose()
