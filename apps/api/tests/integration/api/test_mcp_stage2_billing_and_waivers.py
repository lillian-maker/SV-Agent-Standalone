"""Stage 2 B4+B5+B6 integration & concurrency tests (sell price card, ledger holds, waivers, appeal uphold)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    PublicFormat,
)
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.repositories import ProductRepository
from app.adapters.db.session import get_db_session
from app.adapters.db.tenant_guard import tenant_scope
from app.adapters.db.video_project_models import VideoProjectSubmitAttemptRecord
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.db.video_shot_models import (
    VideoProjectShotRecord,
    VideoProjectShotVersionRecord,
)
from app.adapters.identity.rate_limiter import InMemoryProvisioningRateLimiter
from app.adapters.mcp.models import McpRunRecord
from app.adapters.mcp.store_registry import FakeStoreKeyRegistryService
from app.adapters.sagepack import OfficialKeyRingEntry, OfficialPublicKeyRing
from app.api.problems import ApiProblem
from app.api.routes.delivery import download_delivery_bundle, get_delivery_envelope
from app.api.routes.video_projects import (
    download_project_artifact,
    download_project_review_bundle,
)
from app.application.delivery_envelopes import DeliveryEnvelopeService
from app.application.points_ledger import (
    ArtifactWaivedNotDeliverableError,
    PointsLedgerService,
)
from app.application.video_project_reviews import VideoProjectReviewService
from app.domain.products.entities import (
    FactStatus,
    ProductFact,
    ProductSnapshot,
    ProductSource,
    SourceType,
)
from app.domain.tenancy import AccountContext
from app.domain.video.projects import VideoProjectStatus
from app.domain.video.review import ReviewThresholds
from app.domain.video.scenes import StepKey
from app.main import create_app
from app.settings import settings
from tests.helpers.local_oidc import LocalTestOidcIssuer
from tests.integration.api.conftest import TEST_IDENTITY_HASH_KEY, seed_bearer_identity

pytestmark = pytest.mark.no_test_tenant_scope


class _NoopContactSheet:
    async def create(self, video_path: Path, output_path: Path) -> Path:
        output_path.write_bytes(b"\xff\xd8\xff\xe0dummy-jpeg")
        return output_path


def _rpc(method: str, params: dict[str, Any] | None = None, req_id: int = 1) -> dict[str, Any]:
    payload: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
    if params is not None:
        payload["params"] = params
    return payload


def _ephemeral_ed25519() -> tuple[bytes, str]:
    key = Ed25519PrivateKey.generate()
    priv = key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
    pub = key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode("utf-8")
    return priv, pub


async def _seed_confirmed_product(session: AsyncSession) -> UUID:
    now = datetime.now(UTC)
    repo = ProductRepository(session)
    source = ProductSource.create(
        id=uuid4(),
        source_type=SourceType.MANUAL,
        raw_payload={"title": "B6 Stage2 Serum"},
    )
    await repo.add_source(source)
    snap = ProductSnapshot.create(
        id=uuid4(),
        source_id=source.id,
        title="B6 Stage2 Serum",
        description="Vitamin C brightener",
        category_path=("beauty",),
        images=(),
        created_at=now,
    )
    await repo.add_snapshot(snap)
    fact = ProductFact.create(
        id=uuid4(),
        snapshot_id=snap.id,
        claim_type="feature",
        claim="14天提亮肤色",
        value={"days": 14},
        evidence_kind="source_field",
        evidence_locator="box-front",
        evidence_excerpt="14d radiance",
        confidence="0.98",
        status=FactStatus.CONFIRMED,
        updated_at=now,
    )
    await repo.add_fact(fact)
    return source.id


async def _seed_shot_and_version(
    session: AsyncSession,
    project_id: UUID,
    position: int,
    *,
    clip_sha256: str,
) -> tuple[UUID, UUID]:
    sid = uuid4()
    vid = uuid4()
    now = datetime.now(UTC)
    session.add(
        VideoProjectShotRecord(
            id=sid,
            project_id=project_id,
            position=position,
            visual_prompt=f"shot {position}",
            voiceover_text="demo",
            caption_text="",
            duration_seconds=4,
            status="succeeded",
            current_version_number=1,
            created_at=now,
            updated_at=now,
        )
    )
    await session.flush()
    session.add(
        VideoProjectShotVersionRecord(
            id=vid,
            shot_id=sid,
            project_id=project_id,
            version_number=1,
            prompt_snapshot=f"shot {position}",
            voiceover_snapshot="demo",
            caption_snapshot="",
            duration_seconds=4,
            input_digest=uuid4().hex + uuid4().hex,
            idempotency_key=f"s2-sv-{vid.hex[:12]}",
            clip_sha256=clip_sha256,
            status="succeeded",
            created_at=now,
            updated_at=now,
        )
    )
    await session.flush()
    await session.execute(
        text(
            "UPDATE video_project_shots SET current_version_id = :vid, "
            "current_version_number = 1 WHERE id = :sid"
        ),
        {"vid": vid, "sid": sid},
    )
    return sid, vid


async def _settle_shot_reservation(
    session: AsyncSession,
    tid: UUID,
    project_id: UUID,
    *,
    shot_id: UUID,
    shot_version_id: UUID,
) -> UUID:
    attempt_id = uuid4()
    now = datetime.now(UTC)
    session.add(
        VideoProjectSubmitAttemptRecord(
            id=attempt_id,
            project_id=project_id,
            step_key="seedance_clips",
            operation="video",
            input_digest=uuid4().hex + uuid4().hex,
            idempotency_key=f"s2-att-{attempt_id.hex[:12]}",
            provider="fake",
            model="minimax-video-h3",
            status="accepted",
            shot_id=shot_id,
            shot_version_id=shot_version_id,
            created_at=now,
            updated_at=now,
        )
    )
    await session.flush()
    svc = PointsLedgerService(
        session, tenant_id=tid, sell_price_card_version="sell-provisional-v1"
    )
    await svc.reserve_sell(
        reservation_id=attempt_id,
        idempotency_key=f"s2-res-{attempt_id.hex[:12]}",
        scope_type="video_project",
        operation="video",
        provider="fake",
        model="minimax-video-h3",
        units={"seconds": 4.0},
        resolution="768P",
        project_id=project_id,
        step_key="seedance_clips",
        attempt_id=attempt_id,
    )
    await svc.settle(reservation_id=attempt_id, actual_units={"seconds": 4.0})
    return attempt_id


async def _complete_project_with_envelope(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    project_id: UUID,
    output_root: Path,
    video_bytes: bytes = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom-stage2",
) -> tuple[str, Path]:
    vp_repo = VideoProjectRepository(session, tenant_id=tenant_id)
    proj = await vp_repo.get_for_update(project_id)
    assert proj is not None
    cur = proj
    mp4_rel = f"tenants/{tenant_id}/{project_id}/final.mp4"
    srt_rel = f"tenants/{tenant_id}/{project_id}/captions.srt"
    mp4_file = output_root / mp4_rel
    srt_file = output_root / srt_rel
    mp4_file.parent.mkdir(parents=True, exist_ok=True)
    mp4_file.write_bytes(video_bytes)
    srt_file.write_text("1\n00:00:00,000 --> 00:00:02,000\nStage2 Demo\n", encoding="utf-8")
    mp4_sha = hashlib.sha256(video_bytes).hexdigest()

    while cur.current_step is not None and cur.status is not VideoProjectStatus.COMPLETED:
        if cur.status is VideoProjectStatus.AWAITING_APPROVAL:
            cur = cur.approve_current_gate(decision="approved")
            await vp_repo.save(cur)
            continue
        if cur.current_step.status.value == "pending":
            cur = cur.start_current_step()
            await vp_repo.save(cur)
        step_k = cur.current_step.key
        out_d: dict[str, Any] = {"step": step_k.value, "provider": "test-fake"}
        if step_k is StepKey.ASSEMBLE_FINAL:
            out_d = {
                "step": StepKey.ASSEMBLE_FINAL.value,
                "data": {
                    "storage_path": mp4_rel,
                    "subtitle_path": srt_rel,
                    "sha256": mp4_sha,
                    "duration_seconds": 15.0,
                    "width": 720,
                    "height": 1280,
                    "has_audio": True,
                    "has_subtitles": True,
                    "subtitle_cue_count": 1,
                    "audio_truncated": False,
                    "quality": {
                        "available": True,
                        "mean_volume_db": -16.0,
                        "max_volume_db": -1.5,
                        "silence_seconds": 0.2,
                        "black_seconds": 0.0,
                        "has_audio": True,
                    },
                },
            }
        elif step_k is StepKey.AUDIT:
            out_d = {"step": StepKey.AUDIT.value, "verdict": "pass"}
        cur = cur.complete_current_step(out_d)
        await vp_repo.save(cur)

    rev_svc = VideoProjectReviewService(
        session,
        output_root=output_root,
        thresholds=ReviewThresholds(),
        contact_sheet=_NoopContactSheet(),
    )
    env_svc = DeliveryEnvelopeService(
        session,
        output_root=output_root,
        review_service=rev_svc,
        tenant_id=tenant_id,
    )
    env = await env_svc.mint_if_review_passed(project_id)
    assert env is not None
    return mp4_sha, mp4_file


def _setup_test_app(
    factory: async_sessionmaker[AsyncSession],
    oidc: LocalTestOidcIssuer,
) -> Any:
    app = create_app()
    app.state.jwks_client = oidc.build_jwks_client()
    app.state.provisioning_rate_limiter = InMemoryProvisioningRateLimiter()

    async def _override_session() -> AsyncIterator[AsyncSession]:
        async with factory() as req_sess:
            yield req_sess

    app.dependency_overrides[get_db_session] = _override_session
    return app


async def test_stage2_sell_price_card_provisional_and_dynamic_override(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conc_url = os.environ.get("SV_CONCURRENCY_TEST_DATABASE_URL") or os.environ["TEST_DATABASE_URL"]
    engine = create_async_engine(conc_url, pool_pre_ping=True)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    monkeypatch.setattr(settings, "environment", "test")
    monkeypatch.setattr(settings, "identity_hash_key", SecretStr(TEST_IDENTITY_HASH_KEY))
    monkeypatch.setattr(settings, "resource_ticket_secret", SecretStr("r" * 32))
    monkeypatch.setattr(settings, "mcp_download_secret", SecretStr("d" * 32))
    monkeypatch.setattr(settings, "mcp_fake_store_registry_enabled", True)

    oidc = LocalTestOidcIssuer()
    tenant_id = uuid4()
    billing_id = uuid4()

    try:
        async with factory() as s, s.begin():
            await seed_bearer_identity(
                s,
                tenant_id=tenant_id,
                billing_account_id=billing_id,
                user_id="usr-s2-price",
                issuer=oidc.issuer,
                subject="sub-s2-price",
                email="s2price@example.test",
                role="owner",
                hash_key=TEST_IDENTITY_HASH_KEY.encode(),
            )
            key = await FakeStoreKeyRegistryService(s, settings).issue_key(
                tenant_id=tenant_id,
                created_by="usr-s2-price",
                purpose="external_ai_tool",
                scopes=("store.mcp",),
                monthly_credit_budget=5000,
                single_run_cap=1000,
            )

        app = _setup_test_app(factory, oidc)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. Default provisional sell card (sell-provisional-v1, provisional=True)
            s_def = await client.post(
                "/mcp/v1",
                json=_rpc("tools/call", {"name": "sage_search", "arguments": {"query": "fast-draft"}}),
                headers={"Authorization": f"Bearer {key.raw_secret}"},
            )
            assert s_def.status_code == 200
            wf_def = s_def.json()["result"]["structuredContent"]["workflows"][0]
            assert wf_def["unit_credits"] == 100
            assert wf_def["provisional"] is True
            assert wf_def["price_card_version"] == "sell-provisional-v1"

            d_def = await client.post(
                "/mcp/v1",
                json=_rpc("tools/call", {"name": "sage_describe", "arguments": {"workflow": "s1-product-direct"}}),
                headers={"Authorization": f"Bearer {key.raw_secret}"},
            )
            assert d_def.status_code == 200
            desc_sc = d_def.json()["result"]["structuredContent"]
            assert desc_sc["unit_credits"] == 520
            assert desc_sc["provisional"] is True
            assert desc_sc["price_card_version"] == "sell-provisional-v1"

            q_def = await client.post(
                "/mcp/v1",
                json=_rpc("tools/call", {"name": "sage_quote", "arguments": {"workflow": "fast-draft", "inputs": {"prompt": "default card"}}}),
                headers={"Authorization": f"Bearer {key.raw_secret}"},
            )
            assert q_def.status_code == 200
            q_def_sc = q_def.json()["result"]["structuredContent"]
            assert q_def_sc["estimated_credits"] == 100
            assert q_def_sc["provisional"] is True
            assert q_def_sc["price_card_version"] == "sell-provisional-v1"

            # 2. Custom non-provisional sell price card path must dynamically change search/describe/quote!
            custom_card_file = tmp_path / "custom_sell_cards.json"
            custom_card_file.write_text(
                json.dumps(
                    {
                        "schema_version": "1.0",
                        "default_version": "sell-stage2-v2",
                        "cards": [
                            {
                                "version": "sell-stage2-v2",
                                "effective_from": "2026-12-28T00:00:00Z",
                                "provisional": False,
                                "max_variable_cost_per_credit_cny": "0.025",
                                "storyboard_credits": 150,
                                "tts_assembly_credits_per_shot": 4,
                                "video_credits_per_request_second": {
                                    "standard": 30,
                                    "high": 50,
                                },
                                "allowed_aspect_ratios": ["9:16", "16:9", "1:1"],
                                "mcp_workflow_credits": {
                                    "s1-product-direct": 610,
                                    "s2-brand-campaign": 560,
                                    "s3-influencer-remix": 620,
                                    "s4-live-shoot": 520,
                                    "s5-brand-vlog": 680,
                                    "fast-draft": 250,
                                    "video-quality-review": 0,
                                    "script-fact-validation": 0,
                                },
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            monkeypatch.setattr(settings, "sell_price_card_path", str(custom_card_file))
            monkeypatch.setattr(settings, "sell_price_card_version", "sell-stage2-v2")

            s_v2 = await client.post(
                "/mcp/v1",
                json=_rpc("tools/call", {"name": "sage_search", "arguments": {"query": "fast-draft"}}),
                headers={"Authorization": f"Bearer {key.raw_secret}"},
            )
            assert s_v2.status_code == 200
            wf_v2 = s_v2.json()["result"]["structuredContent"]["workflows"][0]
            assert wf_v2["unit_credits"] == 250
            assert wf_v2["provisional"] is False
            assert wf_v2["price_card_version"] == "sell-stage2-v2"

            q_v2 = await client.post(
                "/mcp/v1",
                json=_rpc("tools/call", {"name": "sage_quote", "arguments": {"workflow": "fast-draft", "inputs": {"prompt": "v2 card"}}}),
                headers={"Authorization": f"Bearer {key.raw_secret}"},
            )
            assert q_v2.status_code == 200
            q_v2_sc = q_v2.json()["result"]["structuredContent"]
            assert q_v2_sc["estimated_credits"] == 250
            assert q_v2_sc["provisional"] is False
            assert q_v2_sc["price_card_version"] == "sell-stage2-v2"
    finally:
        await engine.dispose()


async def test_stage2_ledger_balance_inflight_holds_waiting_user_and_concurrent_race(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conc_url = os.environ.get("SV_CONCURRENCY_TEST_DATABASE_URL") or os.environ["TEST_DATABASE_URL"]
    engine = create_async_engine(conc_url, pool_pre_ping=True)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    monkeypatch.setattr(settings, "environment", "test")
    monkeypatch.setattr(settings, "identity_hash_key", SecretStr(TEST_IDENTITY_HASH_KEY))
    monkeypatch.setattr(settings, "resource_ticket_secret", SecretStr("r" * 32))
    monkeypatch.setattr(settings, "mcp_download_secret", SecretStr("d" * 32))
    monkeypatch.setattr(settings, "mcp_fake_store_registry_enabled", True)
    monkeypatch.setattr(settings, "local_ledger_default_available_credits", 0)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))

    oidc = LocalTestOidcIssuer()
    tenant_main = uuid4()
    tenant_race = uuid4()

    try:
        async with factory() as s, s.begin():
            await seed_bearer_identity(
                s,
                tenant_id=tenant_main,
                billing_account_id=uuid4(),
                user_id="usr-main",
                issuer=oidc.issuer,
                subject="sub-main",
                email="main@example.test",
                role="owner",
                hash_key=TEST_IDENTITY_HASH_KEY.encode(),
            )
            with tenant_scope(tenant_main):
                prod_id = await _seed_confirmed_product(s)
            key_main = await FakeStoreKeyRegistryService(s, settings).issue_key(
                tenant_id=tenant_main,
                created_by="usr-main",
                purpose="external_ai_tool",
                scopes=("store.mcp",),
                monthly_credit_budget=5000,
                single_run_cap=1000,
            )

        async with factory() as s2, s2.begin():
            await seed_bearer_identity(
                s2,
                tenant_id=tenant_race,
                billing_account_id=uuid4(),
                user_id="usr-race",
                issuer=oidc.issuer,
                subject="sub-race",
                email="race@example.test",
                role="owner",
                hash_key=TEST_IDENTITY_HASH_KEY.encode(),
            )
            key_race = await FakeStoreKeyRegistryService(s2, settings).issue_key(
                tenant_id=tenant_race,
                created_by="usr-race",
                purpose="external_ai_tool",
                scopes=("store.mcp",),
                monthly_credit_budget=5000,
                single_run_cap=1000,
            )

        app = _setup_test_app(factory, oidc)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. Fail-closed 0 balance: sage_balance=0, sage_run refuses INSUFFICIENT_CREDITS before creating project
            b0 = await client.post(
                "/mcp/v1",
                json=_rpc("tools/call", {"name": "sage_balance", "arguments": {}}),
                headers={"Authorization": f"Bearer {key_main.raw_secret}"},
            )
            assert b0.status_code == 200
            assert b0.json()["result"]["structuredContent"]["available_credits"] == 0

            q_fail = await client.post(
                "/mcp/v1",
                json=_rpc("tools/call", {"name": "sage_quote", "arguments": {"workflow": "fast-draft", "inputs": {"prompt": "empty wallet"}}}),
                headers={"Authorization": f"Bearer {key_main.raw_secret}"},
            )
            q_fail_id = q_fail.json()["result"]["structuredContent"]["quote_id"]
            r_fail = await client.post(
                "/mcp/v1",
                json=_rpc("tools/call", {"name": "sage_run", "arguments": {"quote_id": q_fail_id, "idempotency_key": "idem-0bal"}}),
                headers={"Authorization": f"Bearer {key_main.raw_secret}"},
            )
            assert r_fail.status_code == 409
            assert r_fail.json()["error"]["data"]["sage_code"] == "INSUFFICIENT_CREDITS"

            # 2. Seed synthetic_credit_limit = 600 -> run s1 (520) -> waiting_user holds 520!
            async with factory() as s, s.begin():
                with tenant_scope(tenant_main):
                    await PointsLedgerRepository(s, tenant_id=tenant_main).set_tenant_synthetic_credit_limit(600)

            b1 = await client.post(
                "/mcp/v1",
                json=_rpc("tools/call", {"name": "sage_balance", "arguments": {}}),
                headers={"Authorization": f"Bearer {key_main.raw_secret}"},
            )
            assert b1.json()["result"]["structuredContent"]["available_credits"] == 600

            q_s1 = await client.post(
                "/mcp/v1",
                json=_rpc(
                    "tools/call",
                    {
                        "name": "sage_quote",
                        "arguments": {
                            "workflow": "s1-product-direct",
                            "inputs": {
                                "product_id": str(prod_id),
                                "product_name": "B6 Stage2 Serum",
                                "selling_points": ["14天提亮肤色"],
                            },
                        },
                    },
                ),
                headers={"Authorization": f"Bearer {key_main.raw_secret}"},
            )
            q_s1_id = q_s1.json()["result"]["structuredContent"]["quote_id"]
            r_s1 = await client.post(
                "/mcp/v1",
                json=_rpc("tools/call", {"name": "sage_run", "arguments": {"quote_id": q_s1_id, "idempotency_key": "idem-s1-hold"}}),
                headers={"Authorization": f"Bearer {key_main.raw_secret}"},
            )
            assert r_s1.status_code == 200
            r_s1_id = r_s1.json()["result"]["structuredContent"]["run_id"]
            proj_s1_id = UUID(r_s1.json()["result"]["structuredContent"]["project_id"])

            # Move project to AWAITING_APPROVAL -> sage_get_run puts run in waiting_user
            async with factory() as s, s.begin():
                with tenant_scope(tenant_main):
                    vp_repo = VideoProjectRepository(s, tenant_id=tenant_main)
                    p = await vp_repo.get_for_update(proj_s1_id)
                    assert p is not None
                    p = p.complete_current_step({"strategy": "ok"})
                    await vp_repo.save(p)
                    p = p.start_current_step()
                    await vp_repo.save(p)
                    p = p.complete_current_step({"scripts": ["bright skin"]})
                    assert p.status is VideoProjectStatus.AWAITING_APPROVAL
                    await vp_repo.save(p)

            g_wait = await client.post(
                "/mcp/v1",
                json=_rpc("tools/call", {"name": "sage_get_run", "arguments": {"run_id": r_s1_id}}),
                headers={"Authorization": f"Bearer {key_main.raw_secret}"},
            )
            assert g_wait.json()["result"]["structuredContent"]["status"] == "waiting_user"

            # waiting_user holds 520 -> remaining available == 80 -> fast-draft (100) must refuse!
            b2 = await client.post(
                "/mcp/v1",
                json=_rpc("tools/call", {"name": "sage_balance", "arguments": {}}),
                headers={"Authorization": f"Bearer {key_main.raw_secret}"},
            )
            b2_sc = b2.json()["result"]["structuredContent"]
            assert b2_sc["available_credits"] == 80
            assert b2_sc["in_flight_hold_credits"] == 520

            q_fast = await client.post(
                "/mcp/v1",
                json=_rpc("tools/call", {"name": "sage_quote", "arguments": {"workflow": "fast-draft", "inputs": {"prompt": "blocked by waiting_user"}}}),
                headers={"Authorization": f"Bearer {key_main.raw_secret}"},
            )
            r_fast_blocked = await client.post(
                "/mcp/v1",
                json=_rpc("tools/call", {"name": "sage_run", "arguments": {"quote_id": q_fast.json()["result"]["structuredContent"]["quote_id"], "idempotency_key": "idem-hold-refused"}}),
                headers={"Authorization": f"Bearer {key_main.raw_secret}"},
            )
            assert r_fast_blocked.status_code == 409
            assert r_fast_blocked.json()["error"]["data"]["sage_code"] == "INSUFFICIENT_CREDITS"

            # Simulate real ledger reserve_sell on proj_s1 (NO double-counting!):
            # 4s standard reserve = 100 credits -> ledger_available = 500, residual hold = 520 - 100 = 420 -> available STILL 80!
            async with factory() as s, s.begin():
                with tenant_scope(tenant_main):
                    ledger_svc = PointsLedgerService(s, tenant_id=tenant_main)
                    res_id = uuid4()
                    await ledger_svc.reserve_sell(
                        reservation_id=res_id,
                        idempotency_key=f"s2-hold-res-{res_id.hex[:8]}",
                        scope_type="video_project",
                        operation="video",
                        provider="fake",
                        model="minimax-video-h3",
                        units={"seconds": 4.0},
                        resolution="768P",
                        project_id=proj_s1_id,
                        step_key="seedance_clips",
                    )

            b3 = await client.post(
                "/mcp/v1",
                json=_rpc("tools/call", {"name": "sage_balance", "arguments": {}}),
                headers={"Authorization": f"Bearer {key_main.raw_secret}"},
            )
            b3_sc = b3.json()["result"]["structuredContent"]
            assert b3_sc["reserved_credits"] == 100
            assert b3_sc["ledger_available_credits"] == 500
            assert b3_sc["in_flight_hold_credits"] == 420
            assert b3_sc["available_credits"] == 80

            # 3. Concurrent 2x sage_run race with ONLY 100 credits on tenant_race -> 1 succeeds, 1 refuses!
            async with factory() as s, s.begin():
                with tenant_scope(tenant_race):
                    await PointsLedgerRepository(s, tenant_id=tenant_race).set_tenant_synthetic_credit_limit(100)

            qr1 = await client.post(
                "/mcp/v1",
                json=_rpc("tools/call", {"name": "sage_quote", "arguments": {"workflow": "fast-draft", "inputs": {"prompt": "race 1"}}}),
                headers={"Authorization": f"Bearer {key_race.raw_secret}"},
            )
            qr2 = await client.post(
                "/mcp/v1",
                json=_rpc("tools/call", {"name": "sage_quote", "arguments": {"workflow": "fast-draft", "inputs": {"prompt": "race 2"}}}),
                headers={"Authorization": f"Bearer {key_race.raw_secret}"},
            )
            q_r1_id = qr1.json()["result"]["structuredContent"]["quote_id"]
            q_r2_id = qr2.json()["result"]["structuredContent"]["quote_id"]

            barrier = asyncio.Barrier(2)

            async def _race_call(qid: str, ikey: str) -> tuple[int, dict[str, Any]]:
                await barrier.wait()
                resp = await client.post(
                    "/mcp/v1",
                    json=_rpc("tools/call", {"name": "sage_run", "arguments": {"quote_id": qid, "idempotency_key": ikey}}),
                    headers={"Authorization": f"Bearer {key_race.raw_secret}"},
                )
                return resp.status_code, resp.json()

            res_a, res_b = await asyncio.gather(
                _race_call(q_r1_id, f"idem-race-1-{uuid4().hex[:8]}"),
                _race_call(q_r2_id, f"idem-race-2-{uuid4().hex[:8]}"),
            )
            statuses = sorted([res_a[0], res_b[0]])
            assert statuses == [200, 409], f"Expected [200, 409], got {res_a}, {res_b}"
            refused_payload = res_a[1] if res_a[0] == 409 else res_b[1]
            assert refused_payload["error"]["data"]["sage_code"] == "INSUFFICIENT_CREDITS"

            async with factory() as check_s:
                with tenant_scope(tenant_race):
                    cnt = await check_s.scalar(
                        select(func.count())
                        .select_from(McpRunRecord)
                        .where(McpRunRecord.tenant_id == tenant_race)
                    )
                    assert int(cnt or 0) == 1
    finally:
        await engine.dispose()


async def test_stage2_waiver_projection_deliverability_gate_and_appeal_upheld_full_e2e(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.worker.reconciler import resolve_mcp_appeal_cli, waive_on_appeal_upheld_cli

    conc_url = os.environ.get("SV_CONCURRENCY_TEST_DATABASE_URL") or os.environ["TEST_DATABASE_URL"]
    engine = create_async_engine(conc_url, pool_pre_ping=True)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    monkeypatch.setattr(settings, "environment", "test")
    monkeypatch.setattr(settings, "database_url", conc_url)
    monkeypatch.setattr(settings, "identity_hash_key", SecretStr(TEST_IDENTITY_HASH_KEY))
    monkeypatch.setattr(settings, "resource_ticket_secret", SecretStr("r" * 32))
    monkeypatch.setattr(settings, "mcp_download_secret", SecretStr("d" * 32))
    monkeypatch.setattr(settings, "mcp_fake_store_registry_enabled", True)
    monkeypatch.setattr(settings, "credits_daily_waiver_project_limit", 1)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))

    priv_pem, pub_pem = _ephemeral_ed25519()
    key_file = tmp_path / "b6-stage2-sagepack.key"
    key_file.write_bytes(priv_pem)
    monkeypatch.setattr(settings, "sagepack_signing_key_id", "b6-s2-key-01")
    monkeypatch.setattr(settings, "sagepack_signing_private_key_file", str(key_file))
    _ = OfficialPublicKeyRing(
        ring_version="1.0.0",
        keys=(
            OfficialKeyRingEntry(
                key_id="b6-s2-key-01",
                signature_alg="ed25519",
                public_key_pem=pub_pem,
                status="active",
                introduced_epoch="1.4",
            ),
        ),
    )

    oidc = LocalTestOidcIssuer()
    tenant_id = uuid4()
    billing_id = uuid4()
    ctx = AccountContext(
        tenant_id=tenant_id,
        tenant_kind="organization",
        tenant_name="B6 Stage2 Tenant",
        role="owner",
        account_id=billing_id,
        user_id="usr-s2-waiver",
        auth_source="web_session",
    )

    try:
        async with factory() as s, s.begin():
            await seed_bearer_identity(
                s,
                tenant_id=tenant_id,
                billing_account_id=billing_id,
                user_id="usr-s2-waiver",
                issuer=oidc.issuer,
                subject="sub-s2-waiver",
                email="s2w@example.test",
                role="owner",
                hash_key=TEST_IDENTITY_HASH_KEY.encode(),
            )
            with tenant_scope(tenant_id):
                await PointsLedgerRepository(s, tenant_id=tenant_id).set_tenant_synthetic_credit_limit(2000)
            key = await FakeStoreKeyRegistryService(s, settings).issue_key(
                tenant_id=tenant_id,
                created_by="usr-s2-waiver",
                purpose="external_ai_tool",
                scopes=("store.mcp",),
                monthly_credit_budget=5000,
                single_run_cap=1000,
            )

        app = _setup_test_app(factory, oidc)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # --- Part A: Run fast-draft A, settle shot reservation, verify downloadable, then uphold appeal ---
            q_a = await client.post(
                "/mcp/v1",
                json=_rpc("tools/call", {"name": "sage_quote", "arguments": {"workflow": "fast-draft", "inputs": {"prompt": "Appeal uphold flow"}}}),
                headers={"Authorization": f"Bearer {key.raw_secret}"},
            )
            r_a = await client.post(
                "/mcp/v1",
                json=_rpc("tools/call", {"name": "sage_run", "arguments": {"quote_id": q_a.json()["result"]["structuredContent"]["quote_id"], "idempotency_key": "idem-s2-a"}}),
                headers={"Authorization": f"Bearer {key.raw_secret}"},
            )
            assert r_a.status_code == 200
            run_a_id = r_a.json()["result"]["structuredContent"]["run_id"]
            proj_a_id = UUID(r_a.json()["result"]["structuredContent"]["project_id"])

            async with factory() as s, s.begin():
                with tenant_scope(tenant_id):
                    sha_a, _ = await _complete_project_with_envelope(
                        s, tenant_id=tenant_id, project_id=proj_a_id, output_root=tmp_path
                    )
                    sh_a, sv_a = await _seed_shot_and_version(s, proj_a_id, 1, clip_sha256="c" * 64)
                    res_a_id = await _settle_shot_reservation(
                        s, tenant_id, proj_a_id, shot_id=sh_a, shot_version_id=sv_a
                    )

            g_a1 = await client.post(
                "/mcp/v1",
                json=_rpc("tools/call", {"name": "sage_get_run", "arguments": {"run_id": run_a_id}}),
                headers={"Authorization": f"Bearer {key.raw_secret}"},
            )
            assert g_a1.status_code == 200
            g_a1_sc = g_a1.json()["result"]["structuredContent"]
            assert g_a1_sc["credits_charged"] == 100  # real ledger settled amount (4s * 25)!
            v_url_a = g_a1_sc["deliverables"]["video_download_url"]
            b_url_a = g_a1_sc["deliverables"]["bundle_download_url"]

            # Sanity check: downloads work 200 BEFORE appeal upheld
            dl_ok = await client.get(v_url_a, headers={"Authorization": f"Bearer {key.raw_secret}"})
            assert dl_ok.status_code == 200

            # Submit sage_appeal on Run A
            app_res = await client.post(
                "/mcp/v1",
                json=_rpc("tools/call", {"name": "sage_appeal", "arguments": {"run_id": run_a_id, "reason": "Audio pop at 3s"}}),
                headers={"Authorization": f"Bearer {key.raw_secret}"},
            )
            assert app_res.status_code == 200
            appeal_a_id = app_res.json()["result"]["structuredContent"]["appeal_id"]

            # Resolve appeal via worker reconciler CLI (uphold -> WAIVER_APPEAL_UPHELD), twice for idempotency!
            rc1 = await resolve_mcp_appeal_cli(
                tenant_id=tenant_id,
                appeal_id=appeal_a_id,
                decision="uphold",
                operator="ops-judge-1",
                note="Confirmed audio click",
                as_json=True,
            )
            rc2 = await resolve_mcp_appeal_cli(
                tenant_id=tenant_id,
                appeal_id=appeal_a_id,
                decision="uphold",
                operator="ops-judge-1",
                note="Confirmed audio click",
                as_json=True,
            )
            assert rc1 == 0 and rc2 == 0

            # Inspect DB waiver row: single WAIVER_APPEAL_UPHELD row, metadata matches B4 conventions
            async with factory() as s:
                with tenant_scope(tenant_id):
                    waivers_a = await PointsLedgerRepository(s, tenant_id=tenant_id).list_waivers_for_project(proj_a_id)
                    assert len(waivers_a) == 1
                    w_a = waivers_a[0]
                    assert w_a.waiver_status == "waived"
                    assert w_a.waiver_reason_code == "WAIVER_APPEAL_UPHELD"
                    assert w_a.original_reservation_id == res_a_id
                    assert w_a.entry_metadata.get("assembled_sha256") == sha_a
                    assert w_a.entry_metadata.get("shot_version_id") == str(sv_a)

                    # Direct service method idempotency returns same row without duplicating!
                    ledger_svc = PointsLedgerService(s, tenant_id=tenant_id)
                    replay_rows = await ledger_svc.waive_on_appeal_upheld(
                        proj_a_id,
                        operator="ops-judge-1",
                        note="Retry check",
                        appeal_id=appeal_a_id,
                    )
                    assert len(replay_rows) == 1
                    assert replay_rows[0].id == w_a.id
                    waivers_after = await PointsLedgerRepository(s, tenant_id=tenant_id).list_waivers_for_project(proj_a_id)
                    assert len(waivers_after) == 1

                    # Check daily round counter was NOT consumed by WAIVER_APPEAL_UPHELD!
                    used_rounds = await PointsLedgerRepository(s, tenant_id=tenant_id).count_waiver_rounds_on_utc_day(
                        datetime.now(UTC)
                    )
                    assert used_rounds == 0

                    # Balance refunded back to full 2000!
                    bal = await PointsLedgerRepository(s, tenant_id=tenant_id).get_tenant_balance_breakdown(default_limit=0)
                    assert bal.available_credits == 2000

            # BOTH MCP downloads MUST return 409 ARTIFACT_WAIVED_NOT_DELIVERABLE!
            for url in (v_url_a, b_url_a):
                dl_blocked = await client.get(url, headers={"Authorization": f"Bearer {key.raw_secret}"})
                assert dl_blocked.status_code == 409, f"{url}: {dl_blocked.text}"
                assert dl_blocked.json()["error"]["reason_code"] == "ARTIFACT_WAIVED_NOT_DELIVERABLE"

            # sage_get_run projects waived status, 0 net credits_charged, NO deliverables!
            g_a2 = await client.post(
                "/mcp/v1",
                json=_rpc("tools/call", {"name": "sage_get_run", "arguments": {"run_id": run_a_id}}),
                headers={"Authorization": f"Bearer {key.raw_secret}"},
            )
            assert g_a2.status_code == 200
            g_a2_sc = g_a2.json()["result"]["structuredContent"]
            assert g_a2_sc["status"] == "waived"
            assert g_a2_sc["credits_charged"] == 0
            assert "deliverables" not in g_a2_sc
            assert g_a2_sc["deliverable_blocked"] is True
            assert g_a2_sc["deliverable_block_code"] == "ARTIFACT_WAIVED_NOT_DELIVERABLE"
            assert g_a2_sc["waiver"]["status"] == "waived"
            assert "WAIVER_APPEAL_UPHELD" in g_a2_sc["waiver"]["reason_codes"]

            # ALL HTTP delivery routes MUST return 409 ARTIFACT_WAIVED_NOT_DELIVERABLE too!
            async with factory() as s:
                with tenant_scope(tenant_id):
                    for fn_name, coro in [
                        ("artifact", download_project_artifact(proj_a_id, s, ctx)),
                        ("review_bundle", download_project_review_bundle(proj_a_id, s)),
                        ("delivery_envelope", get_delivery_envelope(proj_a_id, s, ctx)),
                        ("delivery_bundle", download_delivery_bundle(proj_a_id, s, ctx)),
                    ]:
                        with pytest.raises(ApiProblem) as exc_info:
                            await coro
                        assert exc_info.value.status == 409, f"{fn_name}: {exc_info.value}"
                        assert exc_info.value.code == "ARTIFACT_WAIVED_NOT_DELIVERABLE", fn_name

            # --- Part B: Daily tech-review waiver limit (limit=1) STILL grants 1 full round after appeal! ---
            q_b = await client.post(
                "/mcp/v1",
                json=_rpc("tools/call", {"name": "sage_quote", "arguments": {"workflow": "fast-draft", "inputs": {"prompt": "Tech review quota test"}}}),
                headers={"Authorization": f"Bearer {key.raw_secret}"},
            )
            r_b = await client.post(
                "/mcp/v1",
                json=_rpc("tools/call", {"name": "sage_run", "arguments": {"quote_id": q_b.json()["result"]["structuredContent"]["quote_id"], "idempotency_key": "idem-s2-b"}}),
                headers={"Authorization": f"Bearer {key.raw_secret}"},
            )
            proj_b_id = UUID(r_b.json()["result"]["structuredContent"]["project_id"])
            run_b_id = r_b.json()["result"]["structuredContent"]["run_id"]

            q_c = await client.post(
                "/mcp/v1",
                json=_rpc("tools/call", {"name": "sage_quote", "arguments": {"workflow": "fast-draft", "inputs": {"prompt": "Over-cap freeze projection"}}}),
                headers={"Authorization": f"Bearer {key.raw_secret}"},
            )
            r_c = await client.post(
                "/mcp/v1",
                json=_rpc("tools/call", {"name": "sage_run", "arguments": {"quote_id": q_c.json()["result"]["structuredContent"]["quote_id"], "idempotency_key": "idem-s2-c"}}),
                headers={"Authorization": f"Bearer {key.raw_secret}"},
            )
            proj_c_id = UUID(r_c.json()["result"]["structuredContent"]["project_id"])
            run_c_id = r_c.json()["result"]["structuredContent"]["run_id"]

            async with factory() as s, s.begin():
                with tenant_scope(tenant_id):
                    sha_b, _ = await _complete_project_with_envelope(
                        s, tenant_id=tenant_id, project_id=proj_b_id, output_root=tmp_path
                    )
                    sh_b, sv_b = await _seed_shot_and_version(s, proj_b_id, 1, clip_sha256="d" * 64)
                    await _settle_shot_reservation(s, tenant_id, proj_b_id, shot_id=sh_b, shot_version_id=sv_b)

                    sha_c, _ = await _complete_project_with_envelope(
                        s, tenant_id=tenant_id, project_id=proj_c_id, output_root=tmp_path
                    )
                    sh_c, sv_c = await _seed_shot_and_version(s, proj_c_id, 1, clip_sha256="e" * 64)
                    await _settle_shot_reservation(s, tenant_id, proj_c_id, shot_id=sh_c, shot_version_id=sv_c)

                    ledger_svc = PointsLedgerService(s, tenant_id=tenant_id)
                    wb = await ledger_svc.waive_unqualified_project_charges(proj_b_id, assembled_sha256=sha_b)
                    assert wb.waived_count == 1  # NOT blocked by WAIVER_APPEAL_UPHELD!
                    wc = await ledger_svc.waive_unqualified_project_charges(proj_c_id, assembled_sha256=sha_c)
                    assert wc.frozen_daily_cap_count == 1  # Over limit=1 -> frozen!

            # Run B projects 'waived'; Run C projects 'frozen_daily_cap' / 'frozen_reconciliation' and blocks deliverables!
            g_b = await client.post(
                "/mcp/v1",
                json=_rpc("tools/call", {"name": "sage_get_run", "arguments": {"run_id": run_b_id}}),
                headers={"Authorization": f"Bearer {key.raw_secret}"},
            )
            assert g_b.json()["result"]["structuredContent"]["status"] == "waived"
            assert g_b.json()["result"]["structuredContent"]["waiver"]["status"] == "waived"

            g_c = await client.post(
                "/mcp/v1",
                json=_rpc("tools/call", {"name": "sage_get_run", "arguments": {"run_id": run_c_id}}),
                headers={"Authorization": f"Bearer {key.raw_secret}"},
            )
            g_c_sc = g_c.json()["result"]["structuredContent"]
            assert g_c_sc["status"] == "frozen_reconciliation"
            assert g_c_sc["waiver"]["status"] == "frozen_daily_cap"
            assert "deliverables" not in g_c_sc
            assert g_c_sc["deliverable_blocked"] is True

            # Verify direct worker CLI `waive-on-appeal-upheld` unfreezes frozen Run C cleanly into WAIVER_APPEAL_UPHELD
            rc_w = await waive_on_appeal_upheld_cli(
                tenant_id=tenant_id,
                project_id=proj_c_id,
                operator="ops-direct",
                note="Direct override appeal upheld",
                as_json=True,
            )
            assert rc_w == 0
            async with factory() as s:
                with tenant_scope(tenant_id):
                    bal_final = await PointsLedgerRepository(s, tenant_id=tenant_id).get_tenant_balance_breakdown(default_limit=0)
                    assert bal_final.available_credits == 2000
                    assert bal_final.reconciling_credits == 0
                    with pytest.raises(ArtifactWaivedNotDeliverableError):
                        await PointsLedgerService(s, tenant_id=tenant_id).assert_project_artifact_deliverable(proj_c_id)
    finally:
        await engine.dispose()


async def test_stage2_download_rechecks_envelope_hash_and_credentials(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.adapters.mcp.service import McpService

    conc_url = os.environ.get("SV_CONCURRENCY_TEST_DATABASE_URL") or os.environ["TEST_DATABASE_URL"]
    engine = create_async_engine(conc_url, pool_pre_ping=True)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    monkeypatch.setattr(settings, "environment", "test")
    monkeypatch.setattr(settings, "identity_hash_key", SecretStr(TEST_IDENTITY_HASH_KEY))
    monkeypatch.setattr(settings, "resource_ticket_secret", SecretStr("r" * 32))
    monkeypatch.setattr(settings, "mcp_download_secret", SecretStr("d" * 32))
    monkeypatch.setattr(settings, "mcp_fake_store_registry_enabled", True)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))

    oidc = LocalTestOidcIssuer()
    tenant_id = uuid4()
    other_tenant_id = uuid4()

    try:
        async with factory() as s, s.begin():
            await seed_bearer_identity(
                s,
                tenant_id=tenant_id,
                billing_account_id=uuid4(),
                user_id="usr-s2-dl",
                issuer=oidc.issuer,
                subject="sub-s2-dl",
                email="s2dl@example.test",
                role="owner",
                hash_key=TEST_IDENTITY_HASH_KEY.encode(),
            )
            with tenant_scope(tenant_id):
                await PointsLedgerRepository(s, tenant_id=tenant_id).set_tenant_synthetic_credit_limit(2000)
            key = await FakeStoreKeyRegistryService(s, settings).issue_key(
                tenant_id=tenant_id,
                created_by="usr-s2-dl",
                purpose="external_ai_tool",
                scopes=("store.mcp",),
                monthly_credit_budget=5000,
                single_run_cap=1000,
            )

        async with factory() as s2, s2.begin():
            await seed_bearer_identity(
                s2,
                tenant_id=other_tenant_id,
                billing_account_id=uuid4(),
                user_id="usr-s2-other",
                issuer=oidc.issuer,
                subject="sub-s2-other",
                email="s2other@example.test",
                role="owner",
                hash_key=TEST_IDENTITY_HASH_KEY.encode(),
            )
            key_other = await FakeStoreKeyRegistryService(s2, settings).issue_key(
                tenant_id=other_tenant_id,
                created_by="usr-s2-other",
                purpose="external_ai_tool",
                scopes=("store.mcp",),
                monthly_credit_budget=5000,
                single_run_cap=1000,
            )

        app = _setup_test_app(factory, oidc)
        assert callable(getattr(PointsLedgerService, "waive_on_appeal_upheld", None))
        assert callable(getattr(McpService, "compute_effective_balance_credits", None))

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            q_r = await client.post(
                "/mcp/v1",
                json=_rpc("tools/call", {"name": "sage_quote", "arguments": {"workflow": "fast-draft", "inputs": {"prompt": "Envelope recheck"}}}),
                headers={"Authorization": f"Bearer {key.raw_secret}"},
            )
            r_r = await client.post(
                "/mcp/v1",
                json=_rpc("tools/call", {"name": "sage_run", "arguments": {"quote_id": q_r.json()["result"]["structuredContent"]["quote_id"], "idempotency_key": "idem-dl-recheck"}}),
                headers={"Authorization": f"Bearer {key.raw_secret}"},
            )
            assert r_r.status_code == 200
            run_id = r_r.json()["result"]["structuredContent"]["run_id"]
            proj_id = UUID(r_r.json()["result"]["structuredContent"]["project_id"])

            async with factory() as s, s.begin():
                with tenant_scope(tenant_id):
                    _sha, mp4_file = await _complete_project_with_envelope(
                        s, tenant_id=tenant_id, project_id=proj_id, output_root=tmp_path
                    )

            g_r = await client.post(
                "/mcp/v1",
                json=_rpc("tools/call", {"name": "sage_get_run", "arguments": {"run_id": run_id}}),
                headers={"Authorization": f"Bearer {key.raw_secret}"},
            )
            v_url = g_r.json()["result"]["structuredContent"]["deliverables"]["video_download_url"]

            # Cross-tenant bearer token rejected with 403
            cross_dl = await client.get(v_url, headers={"Authorization": f"Bearer {key_other.raw_secret}"})
            assert cross_dl.status_code == 403

            # Alter artifact bytes on disk -> B5 envelope recompute detects hash mismatch -> 409!
            mp4_file.write_bytes(b"tampered-mp4-bytes-after-token-issued")
            tamper_dl = await client.get(v_url, headers={"Authorization": f"Bearer {key.raw_secret}"})
            assert tamper_dl.status_code == 409
    finally:
        await engine.dispose()
