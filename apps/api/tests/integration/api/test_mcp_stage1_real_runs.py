from __future__ import annotations

import asyncio
import base64
import json
import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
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
from app.adapters.db.video_project_models import VideoProjectOutboxEventRecord
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.identity.rate_limiter import InMemoryProvisioningRateLimiter
from app.adapters.mcp.models import (
    McpAppealRecord,
    McpAuditEventRecord,
    McpRunRecord,
)
from app.adapters.mcp.reconciler import reconcile_expired_mcp_appeals
from app.adapters.mcp.store_registry import FakeStoreKeyRegistryService
from app.adapters.sagepack import OfficialKeyRingEntry, OfficialPublicKeyRing, verify_sagepack
from app.application.delivery_envelopes import DeliveryEnvelopeService
from app.application.video_project_reviews import VideoProjectReviewService
from app.domain.products.entities import (
    FactStatus,
    ProductFact,
    ProductSnapshot,
    ProductSource,
    SourceType,
)
from app.domain.video.projects import VideoProjectStatus
from app.domain.video.review import ReviewThresholds
from app.domain.video.scenes import StepKey
from app.main import create_app
from app.settings import settings
from tests.helpers.local_oidc import LocalTestOidcIssuer
from tests.helpers.rate_limit_clock import pin_studio_rate_limit_clock
from tests.integration.api.conftest import TEST_IDENTITY_HASH_KEY, seed_bearer_identity

_MIN_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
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


async def _seed_product(
    session: AsyncSession,
    *,
    confirmed: bool,
) -> tuple[UUID, UUID]:
    now = datetime.now(UTC)
    repo = ProductRepository(session)
    source = ProductSource.create(
        id=uuid4(),
        source_type=SourceType.MANUAL,
        raw_payload={"title": "B6 Hydration Flask"},
    )
    await repo.add_source(source)
    snap = ProductSnapshot.create(
        id=uuid4(),
        source_id=source.id,
        title="B6 Hydration Flask",
        description="Insulated steel bottle",
        category_path=("home",),
        images=(),
        created_at=now,
    )
    await repo.add_snapshot(snap)
    fact = ProductFact.create(
        id=uuid4(),
        snapshot_id=snap.id,
        claim_type="feature",
        claim="24小时长效保温",
        value={"hours": 24},
        evidence_kind="source_field",
        evidence_locator="box-front",
        evidence_excerpt="24h insulation",
        confidence="0.98",
        status=FactStatus.CONFIRMED if confirmed else FactStatus.PROPOSED,
        updated_at=now,
    )
    await repo.add_fact(fact)
    return source.id, snap.id


async def test_stage1_store_keys_revocation_real_runs_deliverables_and_appeals(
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
    monkeypatch.setattr(settings, "mcp_appeal_window_hours", 72)
    monkeypatch.setattr(settings, "mcp_default_single_run_cap", 50)
    monkeypatch.setattr(settings, "mcp_web_base_url", "https://studio.example.test")
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))

    priv_pem, pub_pem = _ephemeral_ed25519()
    key_file = tmp_path / "b6-sagepack.key"
    key_file.write_bytes(priv_pem)
    monkeypatch.setattr(settings, "sagepack_signing_key_id", "b6-test-key-01")
    monkeypatch.setattr(settings, "sagepack_signing_private_key_file", str(key_file))
    ring = OfficialPublicKeyRing(
        ring_version="1.0.0",
        keys=(
            OfficialKeyRingEntry(
                key_id="b6-test-key-01",
                signature_alg="ed25519",
                public_key_pem=pub_pem,
                status="active",
                introduced_epoch="1.4",
            ),
        ),
    )

    oidc = LocalTestOidcIssuer()
    monkeypatch.setattr(settings, "sage_desktop_oidc_issuer", oidc.issuer)
    monkeypatch.setattr(settings, "sage_desktop_oidc_jwks_uri", oidc.jwks_uri)
    monkeypatch.setattr(settings, "sage_desktop_oidc_audience", oidc.audience)
    monkeypatch.setattr(settings, "sage_desktop_oidc_client_id", None)

    tenant_a = uuid4()
    tenant_b = uuid4()
    billing_a = uuid4()
    billing_b = uuid4()

    try:
        async with factory() as s, s.begin():
            await seed_bearer_identity(
                s,
                tenant_id=tenant_a,
                billing_account_id=billing_a,
                user_id="usr-a1",
                issuer=oidc.issuer,
                subject="sub-a1",
                email="a1@example.test",
                role="owner",
                hash_key=TEST_IDENTITY_HASH_KEY.encode(),
            )
            await seed_bearer_identity(
                s,
                tenant_id=tenant_a,
                billing_account_id=billing_a,
                user_id="usr-a2",
                issuer=oidc.issuer,
                subject="sub-a2",
                email="a2@example.test",
                role="member",
                hash_key=TEST_IDENTITY_HASH_KEY.encode(),
            )
            await seed_bearer_identity(
                s,
                tenant_id=tenant_a,
                billing_account_id=billing_a,
                user_id="usr-low",
                issuer=oidc.issuer,
                subject="sub-low",
                email="low@example.test",
                role="member",
                hash_key=TEST_IDENTITY_HASH_KEY.encode(),
            )
            await seed_bearer_identity(
                s,
                tenant_id=tenant_b,
                billing_account_id=billing_b,
                user_id="usr-b1",
                issuer=oidc.issuer,
                subject="sub-b1",
                email="b1@example.test",
                role="owner",
                hash_key=TEST_IDENTITY_HASH_KEY.encode(),
            )
            with tenant_scope(tenant_a):
                confirmed_prod_id, _ = await _seed_product(s, confirmed=True)
                proposed_prod_id, _ = await _seed_product(s, confirmed=False)
                await PointsLedgerRepository(s, tenant_id=tenant_a).set_tenant_synthetic_credit_limit(5000)

        async with factory() as s, s.begin():
            reg = FakeStoreKeyRegistryService(s, settings)
            key_a1 = await reg.issue_key(
                tenant_id=tenant_a,
                created_by="usr-a1",
                purpose="external_ai_tool",
                scopes=("store.mcp",),
                monthly_credit_budget=5000,
                single_run_cap=1000,
            )
            key_a2 = await reg.issue_key(
                tenant_id=tenant_a,
                created_by="usr-a2",
                purpose="automation",
                scopes=("store.mcp",),
                monthly_credit_budget=5000,
                single_run_cap=1000,
            )
            key_low_cap = await reg.issue_key(
                tenant_id=tenant_a,
                created_by="usr-low",
                purpose="external_ai_tool",
                scopes=("store.mcp",),
                monthly_credit_budget=2000,
                single_run_cap=2,
            )
            key_b1 = await reg.issue_key(
                tenant_id=tenant_b,
                created_by="usr-b1",
                purpose="external_ai_tool",
                scopes=("store.mcp",),
                monthly_credit_budget=2000,
                single_run_cap=500,
            )

        app_1 = create_app()
        app_1.state.jwks_client = oidc.build_jwks_client()
        app_1.state.provisioning_rate_limiter = InMemoryProvisioningRateLimiter()

        async def _override_session() -> AsyncIterator[AsyncSession]:
            async with factory() as req_sess:
                yield req_sess

        app_1.dependency_overrides[get_db_session] = _override_session

        async with AsyncClient(transport=ASGITransport(app=app_1), base_url="http://test") as client:
            # 1. Desktop OIDC Bearer with store.mcp scope works; invalid Bearer produces independent audit row
            bad_res = await client.post(
                "/mcp/v1",
                json=_rpc("tools/list"),
                headers={"Authorization": "Bearer totally-invalid-secret"},
            )
            assert bad_res.status_code == 401
            assert bad_res.json() == {"state": "refused", "code": "desktop-token-signature-invalid"}

            oidc_jwt = oidc.sign(
                sub="sub-a1",
                email="a1@example.test",
                email_verified=True,
                scope="store.mcp desktop.commerce.read",
            )
            oidc_missing_ctx = await client.post(
                "/mcp/v1",
                json=_rpc("tools/list"),
                headers={"Authorization": f"Bearer {oidc_jwt}"},
            )
            assert oidc_missing_ctx.status_code == 400
            assert oidc_missing_ctx.json()["error"]["code"] == "ACCOUNT_CONTEXT_REQUIRED"

            oidc_list = await client.post(
                "/mcp/v1",
                json=_rpc("tools/list"),
                headers={
                    "Authorization": f"Bearer {oidc_jwt}",
                    "X-Billing-Account": str(billing_a),
                },
            )
            assert oidc_list.status_code == 200
            assert len(oidc_list.json()["result"]["tools"]) == 10

            # 2. Audit row survived even on 401 and has zero plaintext secrets
            async with factory() as check_s:
                audits = list(
                    await check_s.scalars(
                        select(McpAuditEventRecord).order_by(McpAuditEventRecord.sequence.desc())
                    )
                )
                assert any(a.http_status == 401 and a.result == "refused" for a in audits)
                assert any(a.credential_path == "desktop_oidc" for a in audits)
                for a in audits:
                    assert "totally-invalid-secret" not in str(a.credential_id or "")
                    assert key_a1.raw_secret not in str(a.credential_id or "")

            # 3. Upload bytes are persisted to DirectUpload + ObjectStore + mcp_uploads
            up_res = await client.post(
                "/mcp/v1",
                json=_rpc(
                    "tools/call",
                    {
                        "name": "sage_upload",
                        "arguments": {
                            "filename": "bottle.png",
                            "content_base64": base64.b64encode(_MIN_PNG).decode(),
                            "purpose": "input",
                        },
                    },
                ),
                headers={"Authorization": f"Bearer {key_a1.raw_secret}"},
            )
            assert up_res.status_code == 200
            file_id = up_res.json()["result"]["structuredContent"]["file_id"]

            # 4. Unconfirmed / missing product_id on fact_binding_required workflow blocked pre-project
            unconfirmed_q = await client.post(
                "/mcp/v1",
                json=_rpc(
                    "tools/call",
                    {
                        "name": "sage_quote",
                        "arguments": {
                            "workflow": "s1-product-direct",
                            "inputs": {
                                "product_id": str(proposed_prod_id),
                                "product_name": "Bottle",
                                "selling_points": ["fake unconfirmed claim"],
                            },
                        },
                    },
                ),
                headers={"Authorization": f"Bearer {key_a1.raw_secret}"},
            )
            assert unconfirmed_q.status_code in {409, 422}

            no_pid_q = await client.post(
                "/mcp/v1",
                json=_rpc(
                    "tools/call",
                    {
                        "name": "sage_quote",
                        "arguments": {
                            "workflow": "s1-product-direct",
                            "inputs": {"product_name": "Bottle", "selling_points": ["24h"]},
                        },
                    },
                ),
                headers={"Authorization": f"Bearer {key_a1.raw_secret}"},
            )
            assert no_pid_q.status_code in {409, 422}

            # 5. Exceeds single_run_cap: sage_quote marks exceeds_single_run_cap=True without confirmation_url;
            #    sage_run refuses 409 before creating VideoProject and leaves audit event committed despite rollback.
            q_low = await client.post(
                "/mcp/v1",
                json=_rpc(
                    "tools/call",
                    {
                        "name": "sage_quote",
                        "arguments": {
                            "workflow": "fast-draft",
                            "inputs": {"prompt": "Quick product reel"},
                        },
                    },
                ),
                headers={"Authorization": f"Bearer {key_low_cap.raw_secret}"},
            )
            assert q_low.status_code == 200
            q_low_sc = q_low.json()["result"]["structuredContent"]
            assert q_low_sc["exceeds_single_run_cap"] is True
            assert "confirmation_url" not in q_low_sc or q_low_sc["confirmation_url"] is None

            r_low = await client.post(
                "/mcp/v1",
                json=_rpc(
                    "tools/call",
                    {
                        "name": "sage_run",
                        "arguments": {
                            "quote_id": q_low_sc["quote_id"],
                            "idempotency_key": f"idem-cap-{uuid4().hex[:8]}",
                        },
                    },
                ),
                headers={"Authorization": f"Bearer {key_low_cap.raw_secret}"},
            )
            assert r_low.status_code == 409
            assert r_low.json()["error"]["data"]["tool_error"] == "SINGLE_RUN_CAP_EXCEEDED"
            assert "单次上限" in r_low.json()["error"]["message"] or "单次上限" in str(
                r_low.json()["error"]["data"]
            )

            # Audit row was committed even though r_low rolled back business changes!
            async with factory() as check_s:
                err_audits = list(
                    await check_s.scalars(
                        select(McpAuditEventRecord).where(
                            McpAuditEventRecord.error_code == "SINGLE_RUN_CAP_EXCEEDED"
                        )
                    )
                )
                assert len(err_audits) >= 1

            # 6. Confirmed s1-product-direct run creates real VideoProject + outbox, hits human gate waiting_user
            q_s1 = await client.post(
                "/mcp/v1",
                json=_rpc(
                    "tools/call",
                    {
                        "name": "sage_quote",
                        "arguments": {
                            "workflow": "s1-product-direct",
                            "inputs": {
                                "product_id": str(confirmed_prod_id),
                                "product_name": "Hydration Flask",
                                "selling_points": ["24小时长效保温"],
                                "context_pointers": {"case_id": "case-b6-1"},
                            },
                            "file_ids": [file_id],
                        },
                    },
                ),
                headers={"Authorization": f"Bearer {key_a1.raw_secret}"},
            )
            assert q_s1.status_code == 200
            q_s1_id = q_s1.json()["result"]["structuredContent"]["quote_id"]

            r_s1 = await client.post(
                "/mcp/v1",
                json=_rpc(
                    "tools/call",
                    {
                        "name": "sage_run",
                        "arguments": {"quote_id": q_s1_id, "idempotency_key": "idem-s1-gate"},
                    },
                ),
                headers={"Authorization": f"Bearer {key_a1.raw_secret}"},
            )
            assert r_s1.status_code == 200
            r_s1_id = r_s1.json()["result"]["structuredContent"]["run_id"]
            proj_s1_id = UUID(r_s1.json()["result"]["structuredContent"]["project_id"])

            # Verify VideoProject & outbox rows exist in DB
            async with factory() as check_s:
                with tenant_scope(tenant_a):
                    proj = await VideoProjectRepository(check_s, tenant_id=tenant_a).get(proj_s1_id)
                    assert proj is not None
                    assert proj.context_pointers.get("case_id") == "case-b6-1"
                    outbox_count = await check_s.scalar(
                        select(func.count())
                        .select_from(VideoProjectOutboxEventRecord)
                        .where(VideoProjectOutboxEventRecord.project_id == proj_s1_id)
                    )
                    assert int(outbox_count or 0) >= 1

                    # Simulate reaching SCRIPT human gate -> AWAITING_APPROVAL (strategy already running via start_next_with_outbox)
                    vp_repo = VideoProjectRepository(check_s, tenant_id=tenant_a)
                    cur_s1 = proj.complete_current_step({"strategy": "ok"})
                    await vp_repo.save(cur_s1)
                    cur_s1 = cur_s1.start_current_step()
                    await vp_repo.save(cur_s1)
                    awaiting = cur_s1.complete_current_step({"scripts": ["line 1"]})
                    assert awaiting.status is VideoProjectStatus.AWAITING_APPROVAL
                    await vp_repo.save(awaiting)
                    await check_s.commit()

            # Cross-restart check: brand-new FastAPI app sees persisted waiting_user & clean web_action_url
            app_2 = create_app()
            app_2.state.jwks_client = oidc.build_jwks_client()
            app_2.state.provisioning_rate_limiter = InMemoryProvisioningRateLimiter()
            app_2.dependency_overrides[get_db_session] = _override_session
            async with AsyncClient(transport=ASGITransport(app=app_2), base_url="http://test") as client2:
                g_gate = await client2.post(
                    "/mcp/v1",
                    json=_rpc("tools/call", {"name": "sage_get_run", "arguments": {"run_id": r_s1_id}}),
                    headers={"Authorization": f"Bearer {key_a1.raw_secret}"},
                )
                assert g_gate.status_code == 200
                gate_sc = g_gate.json()["result"]["structuredContent"]
                assert gate_sc["status"] == "waiting_user"
                assert gate_sc["pending_gate"]["gate_key"] == "script"
                assert "https://studio.example.test/studio/projects/" in gate_sc["web_action_url"]
                assert "token=" not in gate_sc["web_action_url"]
                assert "ticket=" not in gate_sc["web_action_url"]

                # 7. Fast-draft run completed -> B5 envelope -> deliverables & Bearer download + key revocation
                q_fast = await client2.post(
                    "/mcp/v1",
                    json=_rpc(
                        "tools/call",
                        {
                            "name": "sage_quote",
                            "arguments": {"workflow": "fast-draft", "inputs": {"prompt": "Bottle promo"}},
                        },
                    ),
                    headers={"Authorization": f"Bearer {key_a1.raw_secret}"},
                )
                q_fast_id = q_fast.json()["result"]["structuredContent"]["quote_id"]
                r_fast = await client2.post(
                    "/mcp/v1",
                    json=_rpc(
                        "tools/call",
                        {
                            "name": "sage_run",
                            "arguments": {"quote_id": q_fast_id, "idempotency_key": "idem-fast-ok"},
                        },
                    ),
                    headers={"Authorization": f"Bearer {key_a1.raw_secret}"},
                )
                r_fast_id = r_fast.json()["result"]["structuredContent"]["run_id"]
                proj_fast_id = UUID(r_fast.json()["result"]["structuredContent"]["project_id"])

                # Complete fast project + write mp4 + pass review + mint B5 envelope
                async with factory() as s, s.begin():
                    with tenant_scope(tenant_a):
                        proj = await VideoProjectRepository(s, tenant_id=tenant_a).get_for_update(proj_fast_id)
                        assert proj is not None
                        cur = proj
                        mp4_rel = f"tenants/{tenant_a}/{proj_fast_id}/final.mp4"
                        srt_rel = f"tenants/{tenant_a}/{proj_fast_id}/captions.srt"
                        mp4_file = tmp_path / mp4_rel
                        srt_file = tmp_path / srt_rel
                        mp4_file.parent.mkdir(parents=True, exist_ok=True)
                        mp4_bytes = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom-b6-stage1"
                        mp4_file.write_bytes(mp4_bytes)
                        srt_file.write_text(
                            "1\n00:00:00,000 --> 00:00:02,000\nHydration demo\n",
                            encoding="utf-8",
                        )
                        import hashlib as _hl

                        mp4_sha = _hl.sha256(mp4_bytes).hexdigest()
                        vp_fast_repo = VideoProjectRepository(s, tenant_id=tenant_a)
                        while cur.current_step is not None and cur.status is not VideoProjectStatus.COMPLETED:
                            if cur.status is VideoProjectStatus.AWAITING_APPROVAL:
                                cur = cur.approve_current_gate(decision="approved")
                                await vp_fast_repo.save(cur)
                                continue
                            if cur.current_step.status.value == "pending":
                                cur = cur.start_current_step()
                                await vp_fast_repo.save(cur)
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
                            await vp_fast_repo.save(cur)
                        rev_svc = VideoProjectReviewService(
                            s,
                            output_root=tmp_path,
                            thresholds=ReviewThresholds(),
                            contact_sheet=_NoopContactSheet(),
                        )
                        env_svc = DeliveryEnvelopeService(
                            s,
                            output_root=tmp_path,
                            review_service=rev_svc,
                            tenant_id=tenant_a,
                        )
                        env = await env_svc.mint_if_review_passed(proj_fast_id)
                        assert env is not None

                # Query deliverables with key_a1 -> extract video_download_url & bundle_download_url
                g_done = await client2.post(
                    "/mcp/v1",
                    json=_rpc("tools/call", {"name": "sage_get_run", "arguments": {"run_id": r_fast_id}}),
                    headers={"Authorization": f"Bearer {key_a1.raw_secret}"},
                )
                assert g_done.status_code == 200
                done_sc = g_done.json()["result"]["structuredContent"]
                assert done_sc["status"] == "awaiting_acceptance"
                deliv = done_sc["deliverables"]
                v_url = deliv["video_download_url"]
                b_url = deliv["bundle_download_url"]
                assert "/mcp/v1/deliverables/" in v_url
                assert str(tmp_path) not in json.dumps(done_sc)

                # Downloading WITHOUT Bearer must return 401!
                no_bearer = await client2.get(v_url)
                assert no_bearer.status_code == 401

                # Cross-tenant Bearer must return 403!
                cross_t = await client2.get(
                    v_url, headers={"Authorization": f"Bearer {key_b1.raw_secret}"}
                )
                assert cross_t.status_code == 403

                # Downloading WITH valid Bearer key_a1 returns 200 & verifies .sagepack!
                dl_v = await client2.get(
                    v_url, headers={"Authorization": f"Bearer {key_a1.raw_secret}"}
                )
                assert dl_v.status_code == 200
                assert dl_v.content == mp4_bytes

                dl_b = await client2.get(
                    b_url, headers={"Authorization": f"Bearer {key_a1.raw_secret}"}
                )
                assert dl_b.status_code == 200
                assert dl_b.headers["content-type"] == "application/vnd.sage.sagepack+zip"
                verified = verify_sagepack(dl_b.content, key_ring=ring)
                assert verified.verified is True
                assert verified.key_id == "b6-test-key-01"
                assert verified.bundle_id

                # Revoke key_a1 -> key_a1 requests & OLD token v_url rejected, but key_a2 still queries & downloads!
                async with factory() as s, s.begin():
                    await FakeStoreKeyRegistryService(s, settings).revoke_key(
                        key_a1.key_id, reason="rotated"
                    )

                revoked_call = await client2.post(
                    "/mcp/v1",
                    json=_rpc("tools/call", {"name": "sage_get_run", "arguments": {"run_id": r_fast_id}}),
                    headers={"Authorization": f"Bearer {key_a1.raw_secret}"},
                )
                assert revoked_call.status_code == 401
                assert revoked_call.json() == {"state": "refused", "code": "desktop-token-revoked"}

                old_tok_with_a2 = await client2.get(
                    v_url, headers={"Authorization": f"Bearer {key_a2.raw_secret}"}
                )
                assert old_tok_with_a2.status_code == 401

                # Tenant's other valid key (key_a2) queries run -> fresh URL -> downloads 200!
                g_a2 = await client2.post(
                    "/mcp/v1",
                    json=_rpc("tools/call", {"name": "sage_get_run", "arguments": {"run_id": r_fast_id}}),
                    headers={"Authorization": f"Bearer {key_a2.raw_secret}"},
                )
                assert g_a2.status_code == 200
                v_url_2 = g_a2.json()["result"]["structuredContent"]["deliverables"]["video_download_url"]
                dl_v2 = await client2.get(
                    v_url_2, headers={"Authorization": f"Bearer {key_a2.raw_secret}"}
                )
                assert dl_v2.status_code == 200
                assert dl_v2.content == mp4_bytes

                # 8. Appeal with appeal PNG + independent accept blocking -> auto-accept reconciler check
                appeal_up = await client2.post(
                    "/mcp/v1",
                    json=_rpc(
                        "tools/call",
                        {
                            "name": "sage_upload",
                            "arguments": {
                                "filename": "defect.png",
                                "content_base64": base64.b64encode(_MIN_PNG).decode(),
                                "purpose": "appeal",
                            },
                        },
                    ),
                    headers={"Authorization": f"Bearer {key_a2.raw_secret}"},
                )
                assert appeal_up.status_code == 200
                appeal_fid = appeal_up.json()["result"]["structuredContent"]["file_id"]

                app_res = await client2.post(
                    "/mcp/v1",
                    json=_rpc(
                        "tools/call",
                        {
                            "name": "sage_appeal",
                            "arguments": {
                                "run_id": r_fast_id,
                                "reason": "Audio slightly desynced",
                                "file_ids": [appeal_fid],
                            },
                        },
                    ),
                    headers={"Authorization": f"Bearer {key_a2.raw_secret}"},
                )
                assert app_res.status_code == 200
                assert app_res.json()["result"]["structuredContent"]["status"] == "open"

                # Accept blocked while appeal is open
                acc_blocked = await client2.post(
                    "/mcp/v1",
                    json=_rpc("tools/call", {"name": "sage_accept", "arguments": {"run_id": r_fast_id}}),
                    headers={"Authorization": f"Bearer {key_a2.raw_secret}"},
                )
                assert acc_blocked.status_code == 409
                assert acc_blocked.json()["error"]["data"]["sage_code"] == "APPEAL_OPEN"

        # 9. Reconciler auto-accept expired awaiting_acceptance run (> 72h)
        async with factory() as s, s.begin():
            expired_run_id = f"run-exp-{uuid4().hex[:12]}"
            q_dummy_id = f"quote-exp-{uuid4().hex[:12]}"
            now_ts = datetime.now(UTC)
            await s.execute(
                text(
                    """
                    INSERT INTO mcp_quotes (
                        quote_id, tenant_id, key_id, actor_id, workflow_slug,
                        inputs_json, inputs_digest, file_ids, estimated_credits, credit_ceiling,
                        sell_price_card_version, provisional, exceeds_single_run_cap,
                        expires_at, created_at
                    ) VALUES (
                        :qid, :tid, NULL, 'usr-a2', 'fast-draft',
                        '{}'::jsonb, :dig, '[]'::jsonb, 100, 100,
                        'sell-provisional-v1', true, false,
                        :exp, :now
                    )
                    """
                ),
                {
                    "qid": q_dummy_id,
                    "tid": tenant_a,
                    "dig": "0" * 64,
                    "exp": now_ts - timedelta(hours=1),
                    "now": now_ts - timedelta(hours=74),
                },
            )
            await s.execute(
                text(
                    """
                    INSERT INTO mcp_runs (
                        run_id, tenant_id, quote_id, workflow_slug, initiator_actor_id,
                        credential_path, status, credit_ceiling, sell_price_card_version,
                        provisional, appeal_window_hours, appeal_deadline, created_at, updated_at
                    ) VALUES (
                        :rid, :tid, :qid, 'fast-draft', 'usr-a2',
                        'store_api_key', 'awaiting_acceptance', 100, 'sell-provisional-v1',
                        true, 72, :deadline, :created, :created
                    )
                    """
                ),
                {
                    "rid": expired_run_id,
                    "tid": tenant_a,
                    "qid": q_dummy_id,
                    "deadline": now_ts - timedelta(minutes=5),
                    "created": now_ts - timedelta(hours=73),
                },
            )
        count1 = await reconcile_expired_mcp_appeals(factory, now=datetime.now(UTC))
        count2 = await reconcile_expired_mcp_appeals(factory, now=datetime.now(UTC))
        assert count1 >= 1
        assert count2 == 0  # idempotent!
    finally:
        await engine.dispose()


async def test_stage1_concurrent_run_accept_appeal_cli_and_rate_limits(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.adapters.mcp.auth import sign_deliverable_token
    from app.adapters.mcp.cli import run_cli

    conc_url = os.environ.get("SV_CONCURRENCY_TEST_DATABASE_URL") or os.environ["TEST_DATABASE_URL"]
    engine = create_async_engine(conc_url, pool_pre_ping=True)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    monkeypatch.setattr(settings, "environment", "test")
    monkeypatch.setattr(settings, "identity_hash_key", SecretStr(TEST_IDENTITY_HASH_KEY))
    monkeypatch.setattr(settings, "resource_ticket_secret", SecretStr("r" * 32))
    monkeypatch.setattr(settings, "mcp_download_secret", SecretStr("d" * 32))
    monkeypatch.setattr(settings, "mcp_fake_store_registry_enabled", True)
    monkeypatch.setattr(settings, "mcp_appeal_window_hours", 72)
    monkeypatch.setattr(settings, "mcp_key_rate_limit_per_minute", 50)
    monkeypatch.setattr(settings, "mcp_quote_ttl_seconds", 60)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    pin_studio_rate_limit_clock(monkeypatch)

    oidc = LocalTestOidcIssuer()
    tenant_id = uuid4()
    billing_id = uuid4()

    try:
        async with factory() as s, s.begin():
            await seed_bearer_identity(
                s,
                tenant_id=tenant_id,
                billing_account_id=billing_id,
                user_id="usr-conc-1",
                issuer=oidc.issuer,
                subject="sub-conc-1",
                email="conc1@example.test",
                role="owner",
                hash_key=TEST_IDENTITY_HASH_KEY.encode(),
            )
            await seed_bearer_identity(
                s,
                tenant_id=tenant_id,
                billing_account_id=billing_id,
                user_id="usr-conc-2",
                issuer=oidc.issuer,
                subject="sub-conc-2",
                email="conc2@example.test",
                role="member",
                hash_key=TEST_IDENTITY_HASH_KEY.encode(),
            )
            reg = FakeStoreKeyRegistryService(s, settings)
            key_1 = await reg.issue_key(
                tenant_id=tenant_id,
                created_by="usr-conc-1",
                purpose="external_ai_tool",
                scopes=("store.mcp",),
                monthly_credit_budget=5000,
                single_run_cap=1000,
            )
            key_2 = await reg.issue_key(
                tenant_id=tenant_id,
                created_by="usr-conc-2",
                purpose="external_ai_tool",
                scopes=("store.mcp",),
                monthly_credit_budget=5000,
                single_run_cap=1000,
            )
            with tenant_scope(tenant_id):
                await PointsLedgerRepository(s, tenant_id=tenant_id).set_tenant_synthetic_credit_limit(5000)

        app = create_app()
        app.state.jwks_client = oidc.build_jwks_client()
        app.state.provisioning_rate_limiter = InMemoryProvisioningRateLimiter()

        async def _override_session() -> AsyncIterator[AsyncSession]:
            async with factory() as req_sess:
                yield req_sess

        app.dependency_overrides[get_db_session] = _override_session

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. Expired & tampered download tokens rejected 401
            bad_tok_res = await client.get(
                "/mcp/v1/deliverables/not-a-valid-token",
                headers={"Authorization": f"Bearer {key_1.raw_secret}"},
            )
            assert bad_tok_res.status_code == 401

            expired_tok = sign_deliverable_token(
                settings,
                tenant_id=tenant_id,
                key_id=key_1.key_id,
                actor_id="usr-conc-1",
                run_id="run-x",
                project_id=uuid4(),
                artifact_id="env-x-v1",
                file_kind="video",
                content_hash="a" * 64,
                ttl_seconds=-10,
            )
            exp_tok_res = await client.get(
                f"/mcp/v1/deliverables/{expired_tok}",
                headers={"Authorization": f"Bearer {key_1.raw_secret}"},
            )
            assert exp_tok_res.status_code == 401

            # 2. Expired quote rejected before creating VideoProject
            q_exp = await client.post(
                "/mcp/v1",
                json=_rpc(
                    "tools/call",
                    {"name": "sage_quote", "arguments": {"workflow": "fast-draft", "inputs": {"prompt": "exp"}}},
                ),
                headers={"Authorization": f"Bearer {key_2.raw_secret}"},
            )
            q_exp_id = q_exp.json()["result"]["structuredContent"]["quote_id"]
            async with factory() as s, s.begin():
                await s.execute(
                    text(
                        "UPDATE mcp_quotes "
                        "SET created_at = NOW() - interval '2 minutes', "
                        "expires_at = NOW() - interval '1 minute' "
                        "WHERE quote_id = :qid"
                    ),
                    {"qid": q_exp_id},
                )
            run_exp = await client.post(
                "/mcp/v1",
                json=_rpc("tools/call", {"name": "sage_run", "arguments": {"quote_id": q_exp_id, "idempotency_key": "idem-exp"}}),
                headers={"Authorization": f"Bearer {key_2.raw_secret}"},
            )
            assert run_exp.status_code == 409
            assert run_exp.json()["error"]["data"]["tool_error"] == "QUOTE_EXPIRED"

            # 3. Concurrent sage_run with same idempotency_key creates only 1 VideoProject
            q_conc = await client.post(
                "/mcp/v1",
                json=_rpc(
                    "tools/call",
                    {"name": "sage_quote", "arguments": {"workflow": "fast-draft", "inputs": {"prompt": "barrier"}}},
                ),
                headers={"Authorization": f"Bearer {key_2.raw_secret}"},
            )
            q_conc_id = q_conc.json()["result"]["structuredContent"]["quote_id"]
            idem_conc = f"idem-conc-{uuid4().hex[:8]}"
            barrier = asyncio.Barrier(2)

            async def _hit() -> tuple[int, dict[str, Any]]:
                await barrier.wait()
                resp = await client.post(
                    "/mcp/v1",
                    json=_rpc("tools/call", {"name": "sage_run", "arguments": {"quote_id": q_conc_id, "idempotency_key": idem_conc}}),
                    headers={"Authorization": f"Bearer {key_2.raw_secret}"},
                )
                return resp.status_code, resp.json()

            (s1, p1), (s2, p2) = await asyncio.gather(_hit(), _hit())
            assert s1 == 200 and s2 == 200
            sc1, sc2 = p1["result"]["structuredContent"], p2["result"]["structuredContent"]
            assert sc1["run_id"] == sc2["run_id"]
            assert sc1["project_id"] == sc2["project_id"]
            assert sorted([sc1["idempotent_replay"], sc2["idempotent_replay"]]) == [False, True]

            # 4. Per-key rate limit hits 429 RATE_LIMITED
            monkeypatch.setattr(settings, "mcp_key_rate_limit_per_minute", 4)
            statuses = []
            for idx in range(5):
                r = await client.post(
                    "/mcp/v1",
                    json=_rpc("tools/call", {"name": "sage_search", "arguments": {"lang": "en", "include_market": True}}, req_id=idx + 10),
                    headers={"Authorization": f"Bearer {key_1.raw_secret}"},
                )
                statuses.append(r.status_code)
            assert 429 in statuses

            # 5. Operator CLI resolves appeal -> WAIVER_APPEAL_UPHELD (idempotent, operator + note)
            run_app_id = f"run-cli-{uuid4().hex[:10]}"
            q_app_id = f"quote-cli-{uuid4().hex[:10]}"
            async with factory() as s, s.begin():
                now_ts = datetime.now(UTC)
                await s.execute(
                    text(
                        """
                        INSERT INTO mcp_quotes (
                            quote_id, tenant_id, key_id, actor_id, workflow_slug,
                            inputs_json, inputs_digest, file_ids, estimated_credits, credit_ceiling,
                            sell_price_card_version, provisional, exceeds_single_run_cap,
                            expires_at, created_at
                        ) VALUES (
                            :qid, :tid, :kid, 'usr-conc-1', 'fast-draft',
                            '{}'::jsonb, :dig, '[]'::jsonb, 100, 100,
                            'sell-provisional-v1', true, false, :exp, :now
                        )
                        """
                    ),
                    {"qid": q_app_id, "tid": tenant_id, "kid": key_1.key_id, "dig": "1" * 64, "exp": now_ts + timedelta(minutes=10), "now": now_ts},
                )
                await s.execute(
                    text(
                        """
                        INSERT INTO mcp_runs (
                            run_id, tenant_id, quote_id, workflow_slug, initiator_actor_id,
                            key_id, credential_path, status, credit_ceiling, sell_price_card_version,
                            provisional, appeal_window_hours, appeal_deadline, created_at, updated_at
                        ) VALUES (
                            :rid, :tid, :qid, 'fast-draft', 'usr-conc-1',
                            :kid, 'store_api_key', 'awaiting_acceptance', 100, 'sell-provisional-v1',
                            true, 72, :dl, :now, :now
                        )
                        """
                    ),
                    {"rid": run_app_id, "tid": tenant_id, "qid": q_app_id, "kid": key_1.key_id, "dl": now_ts + timedelta(hours=72), "now": now_ts},
                )

            monkeypatch.setattr(settings, "mcp_key_rate_limit_per_minute", 100)
            app_res = await client.post(
                "/mcp/v1",
                json=_rpc("tools/call", {"name": "sage_appeal", "arguments": {"run_id": run_app_id, "reason": "Glitch"}}),
                headers={"Authorization": f"Bearer {key_1.raw_secret}"},
            )
            assert app_res.status_code == 200
            appeal_id = app_res.json()["result"]["structuredContent"]["appeal_id"]

            code1 = await run_cli(
                [
                    "resolve-appeal",
                    "--appeal-id",
                    appeal_id,
                    "--decision",
                    "uphold",
                    "--operator",
                    "ops-alice",
                    "--notes",
                    "Verified frame corruption",
                ],
                session_factory=factory,
                cfg=settings,
            )
            code2 = await run_cli(
                [
                    "resolve-appeal",
                    "--appeal-id",
                    appeal_id,
                    "--decision",
                    "uphold",
                    "--operator",
                    "ops-alice",
                    "--notes",
                    "Verified frame corruption",
                ],
                session_factory=factory,
                cfg=settings,
            )
            assert code1 == 0 and code2 == 0
            async with factory() as s:
                with tenant_scope(tenant_id):
                    rec = await s.get(McpAppealRecord, appeal_id)
                    assert rec is not None
                    assert rec.status == "upheld_waived"
                    assert rec.resolved_by == "ops-alice"
                    run_rec = await s.get(McpRunRecord, run_app_id)
                    assert run_rec is not None
                    assert run_rec.status == "waived"
    finally:
        await engine.dispose()

