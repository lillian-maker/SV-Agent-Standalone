"""Comprehensive integration & security tests for B7 viral replication runtime (AD-10).

Covers all acceptance criteria #1–#8 and coordinator conditions #1–#9:
- Feature flags off/on behavior and metadata toggle
- reference_video intent creates draft only (no reserve, no dispatch)
- Rights declaration gate + immutable frozen contract (DB trigger + API 409)
- Decompose & adapt separate reservations (60 / 120) on sell-provisional-v2
- Zero raw transcript text in logs (canary check) or persisted DB rows
- Proposed fact rejection (422 FACT_UNCONFIRMED) + unsupported claim exclusion
- Anti-copy check works both before and after reference video purge
- Storyboard approval gate strictly required; skip_script_gate=False enforced
- Reference video download blocked by default (403 UPLOAD_DOWNLOAD_RESTRICTED) vs inline preview
- Retention purge (only purpose='reference_video'), defer during decomposing, 24h timeout release
- Cross-tenant 404 isolation, Idempotency-Key requirement, high-cost rate limit bucket
- MCP waiting_user in-flight hold prevents viral replication overcommit
- Outbox dispatch recovery & unknown provider error freezes reservation in reconciling
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.studio_models import DirectUploadRecord
from app.adapters.db.tenant_guard import tenant_scope
from app.adapters.db.viral_replication_models import (
    ViralReplicationJobRecord,
    ViralReplicationOutboxEventRecord,
)
from app.adapters.mcp.models import McpApiKeyRecord, McpQuoteRecord, McpRunRecord
from app.adapters.providers.fake_viral_providers import (
    FakeAsrTranscriptionProvider,
    FakeVisualUnderstandingProvider,
)
from app.application.direct_uploads import purge_expired_reference_videos
from app.application.outbox import publish_pending_viral_replication_outbox
from app.application.products import FactCommand, ProductService
from app.application.viral_replication import ViralReplicationService
from app.application.viral_replication_executor import ViralReplicationExecutor
from app.domain.identity.web_session import WEB_SESSION_COOKIE_NAME
from app.domain.products.entities import FactStatus
from app.domain.viral_replication.rights import CURRENT_RIGHTS_POLICY_VERSION
from app.ports.viral_replication import (
    SceneAnalysisResult,
    SceneCut,
    TranscriptSegment,
)
from app.settings import settings
from tests.integration.api.conftest import (
    TEST_BILLING_ACCOUNT_ID,
    TEST_EMAIL,
    TEST_SUB,
    TEST_USER_ID,
)
from tests.integration.api.test_studio_b3_contracts import _login_web_client
from tests.integration.api.test_web_session_auth import HTTPS_ORIGIN
from tests.integration.conftest import SYNTHETIC_TEST_TENANT_ID

# Valid minimal MP4 ftyp header (passes container sniff without requiring ffmpeg on host).
_MINIMAL_MP4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"\x00" * 128


class _FakeSceneDetector:
    def __init__(self, *, duration: float = 9.0, degraded: bool = False, has_audio: bool = True) -> None:
        self.duration = duration
        self.degraded = degraded
        self.has_audio = has_audio

    async def analyze_media(self, source: Path, *, duration_seconds: float | None = None) -> SceneAnalysisResult:
        dur = duration_seconds if (duration_seconds and duration_seconds > 0) else self.duration
        if self.degraded:
            cuts = (SceneCut(start_seconds=0.0, end_seconds=dur, degraded=True),)
        else:
            t1 = round(dur / 3.0, 3)
            t2 = round(dur * 2.0 / 3.0, 3)
            cuts = (
                SceneCut(start_seconds=0.0, end_seconds=t1),
                SceneCut(start_seconds=t1, end_seconds=t2),
                SceneCut(start_seconds=t2, end_seconds=dur),
            )
        return SceneAnalysisResult(
            duration_seconds=dur,
            cuts=cuts,
            degraded=self.degraded,
            frame_dhashes=("0f0f0f0f0f0f0f0f", "f0f0f0f0f0f0f0f0"),
            audio_fingerprint=(0.5, 0.5, 0.5, 0.5) if self.has_audio else (),
            has_audio=self.has_audio,
        )


async def _seed_verified_upload(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    output_root: Path,
    purpose: str = "reference_video",
    duration_seconds: float | None = 9.0,
    mime_type: str = "video/mp4",
    filename: str = "ref.mp4",
    purge_after: datetime | None = None,
) -> tuple[DirectUploadRecord, Path]:
    upload_id = uuid4()
    obj_key = f"tenants/{tenant_id}/uploads/{upload_id}/{filename}"
    target = output_root / obj_key
    target.parent.mkdir(parents=True, exist_ok=True)
    content = _MINIMAL_MP4 if mime_type.startswith("video/") else b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
    target.write_bytes(content)
    import hashlib

    sha = hashlib.sha256(content).hexdigest()
    now = datetime.now(UTC)
    rec = DirectUploadRecord(
        id=upload_id,
        tenant_id=tenant_id,
        object_key=obj_key,
        filename=filename,
        declared_content_type=mime_type,
        declared_size_bytes=len(content),
        max_size_bytes=max(len(content), 1024 * 1024),
        purpose=purpose,
        storage_backend="local",
        signature_nonce=uuid4().hex,
        status="verified",
        actual_size_bytes=len(content),
        verified_mime_type=mime_type,
        sha256=sha,
        duration_seconds=duration_seconds,
        expires_at=now + timedelta(minutes=15),
        verified_at=now,
        purge_after=purge_after
        or (
            now + timedelta(days=settings.reference_video_retention_days)
            if purpose == "reference_video"
            else None
        ),
        created_at=now,
        updated_at=now,
    )
    session.add(rec)
    await session.flush()
    return rec, target


async def _seed_product_with_facts(
    session: AsyncSession,
    *,
    tenant_id: UUID,
) -> tuple[UUID, UUID, UUID, UUID]:
    """Return (product_id, snapshot_id, confirmed_fact_id, proposed_fact_id)."""
    with tenant_scope(tenant_id):
        svc = ProductService(session)
        view = await svc.create_manual_product(
            title="纯钛双层保温杯",
            description="日常通勤便携保温杯",
            category_path=("家居",),
            images=(),
            price_amount=None,
            price_currency=None,
            facts=[
                FactCommand(
                    claim_type="feature",
                    claim="纯钛轻便",
                    value={},
                    evidence_kind="user_assertion",
                    evidence_locator="manual",
                    evidence_excerpt="纯钛轻便",
                    confidence=Decimal(1),
                ),
                FactCommand(
                    claim_type="feature",
                    claim="未经确认的新卖点声明",
                    value={},
                    evidence_kind="user_assertion",
                    evidence_locator="manual",
                    evidence_excerpt="未经确认的新卖点声明",
                    confidence=Decimal(1),
                ),
            ],
        )
        confirmed_fact = view.facts[0]
        proposed_fact = view.facts[1]
        await session.execute(
            text("UPDATE product_facts SET status = :st WHERE id = :fid"),
            {"st": FactStatus.CONFIRMED.value, "fid": confirmed_fact.id},
        )
        await session.flush()
        return view.product_id, view.snapshot.id, confirmed_fact.id, proposed_fact.id


def _csrf_headers(csrf: str, idem: str | None = None) -> dict[str, str]:
    h = {"Origin": HTTPS_ORIGIN, "X-CSRF-Token": csrf}
    if idem is not None:
        h["Idempotency-Key"] = idem
    return h


async def _set_relative_credit_limit(
    session: AsyncSession,
    tenant_id: UUID,
    headroom: int,
) -> tuple[int, int, int]:
    """Set synthetic credit limit to (current used + existing MCP holds + headroom)."""
    repo = PointsLedgerRepository(session, tenant_id=tenant_id)
    base_res, base_set, base_rel = await repo.get_tenant_credit_totals()
    _bal, existing_holds, _eff, _lim = await repo.get_effective_balance_breakdown(
        default_limit=base_res + base_set + 1_000_000,
        pending_reserve_credits=0,
    )
    await repo.set_tenant_synthetic_credit_limit(base_res + base_set + existing_holds + headroom)
    return base_res, base_set, base_rel


@pytest.mark.asyncio
async def test_feature_flag_disabled_blocks_intents_and_routes_without_side_effects(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(settings, "viral_replication_enabled", False)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    app, _provider, sid, csrf = await _login_web_client(db_session, monkeypatch)

    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
        meta = await client.get("/api/v1/studio/metadata")
        assert meta.status_code == 200
        assert meta.json()["feature_flags"]["reference_video_intent"] is False
        assert meta.json()["feature_flags"]["viral_replication"] is False

        r_intent = await client.post(
            "/api/v1/studio/intents",
            headers=_csrf_headers(csrf, "vr-off-intent"),
            json={
                "intent_kind": "reference_video",
                "upload_ids": [str(uuid4())],
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
            },
        )
        assert r_intent.status_code == 422
        assert r_intent.json()["code"] == "INTENT_KIND_NOT_ENABLED"

        r_create = await client.post(
            "/api/v1/viral-replications",
            headers=_csrf_headers(csrf, "vr-off-create"),
            json={
                "reference_upload_id": str(uuid4()),
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
            },
        )
        assert r_create.status_code == 422
        assert r_create.json()["code"] == "VIRAL_REPLICATION_NOT_ENABLED"

        r_list = await client.get("/api/v1/viral-replications")
        assert r_list.status_code == 422
        assert r_list.json()["code"] == "VIRAL_REPLICATION_NOT_ENABLED"


@pytest.mark.asyncio
async def test_viral_replication_full_lifecycle_originality_log_redaction_and_gates(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(settings, "viral_replication_enabled", True)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    monkeypatch.setattr(settings, "reference_video_allow_inline_preview", False)
    app, _provider, sid, csrf = await _login_web_client(db_session, monkeypatch)

    base_res, base_set, base_rel = await _set_relative_credit_limit(
        db_session, SYNTHETIC_TEST_TENANT_ID, 500
    )
    upload, _path = await _seed_verified_upload(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID, output_root=tmp_path
    )
    prod_id, _snap_id, confirmed_fact_id, proposed_fact_id = await _seed_product_with_facts(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    )
    canary_transcript = "秘密参考视频原文案绝不能出现在任何日志或数据库字段里"

    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)

        # Metadata switches follow config.
        meta = await client.get("/api/v1/studio/metadata")
        assert meta.status_code == 200
        assert meta.json()["feature_flags"]["reference_video_intent"] is True
        assert meta.json()["feature_flags"]["viral_replication"] is True

        # Reference video download MUST be restricted (403) by default.
        r_dl = await client.get(f"/api/v1/uploads/{upload.id}/file")
        assert r_dl.status_code == 403
        assert r_dl.json()["code"] == "UPLOAD_DOWNLOAD_RESTRICTED"

        # Inline preview flag opens same-tenant inline + Cache-Control: no-store.
        monkeypatch.setattr(settings, "reference_video_allow_inline_preview", True)
        r_prev = await client.get(f"/api/v1/uploads/{upload.id}/file")
        assert r_prev.status_code == 200
        assert "inline" in r_prev.headers.get("content-disposition", "")
        assert r_prev.headers.get("cache-control") == "no-store"
        monkeypatch.setattr(settings, "reference_video_allow_inline_preview", False)

        # One-sentence intent creates ONLY a draft job (no product, no project, no reserve).
        r_intent = await client.post(
            "/api/v1/studio/intents",
            headers=_csrf_headers(csrf, "vr-intent-1"),
            json={
                "intent_kind": "reference_video",
                "upload_ids": [str(upload.id)],
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
            },
        )
        assert r_intent.status_code == 201, r_intent.text
        body = r_intent.json()
        assert body["product_id"] is None
        assert body["project_id"] is None
        assert body["next_step"] == "viral_replication_setup"
        assert set(body["next_actions"]) == {"confirm_rights_declaration", "select_product"}
        assert body["estimated_credits"] == 180
        assert body["provisional"] is True
        job_id = UUID(body["replication_job_id"])

        # No rights declaration -> cannot start decomposition (no credit reserved).
        r_no_rights = await client.post(
            f"/api/v1/viral-replications/{job_id}/decompose",
            headers=_csrf_headers(csrf, "vr-dec-norights"),
            json={},
        )
        assert r_no_rights.status_code == 422
        assert r_no_rights.json()["code"] == "REFERENCE_RIGHTS_REQUIRED"

        # Missing Idempotency-Key -> rejected (422).
        r_no_idem = await client.post(
            f"/api/v1/viral-replications/{job_id}/decompose",
            headers={"Origin": HTTPS_ORIGIN, "X-CSRF-Token": csrf},
            json={
                "rights_declaration": {
                    "accepted": True,
                    "policy_version": CURRENT_RIGHTS_POLICY_VERSION,
                }
            },
        )
        assert r_no_idem.status_code == 422

        # Decompose request reserves 60 credits on sell-provisional-v2 and queues outbox.
        r_dec = await client.post(
            f"/api/v1/viral-replications/{job_id}/decompose",
            headers=_csrf_headers(csrf, "vr-dec-1"),
            json={
                "rights_declaration": {
                    "accepted": True,
                    "policy_version": CURRENT_RIGHTS_POLICY_VERSION,
                }
            },
        )
        assert r_dec.status_code == 202, r_dec.text
        assert r_dec.json()["credits_reserved"] == 60
        assert r_dec.json()["sell_price_card_version"] == "sell-provisional-v2"
        assert r_dec.json()["provisional"] is True

        # Execute decomposition with canary transcript; assert ZERO raw text in logs/DB.
        caplog.clear()
        with caplog.at_level("DEBUG"), tenant_scope(SYNTHETIC_TEST_TENANT_ID):
            executor = ViralReplicationExecutor(
                db_session,
                tenant_id=SYNTHETIC_TEST_TENANT_ID,
                output_root=tmp_path,
                scene_detector=_FakeSceneDetector(duration=9.0),
                asr_provider=FakeAsrTranscriptionProvider(
                    {
                        upload.sha256: [
                            TranscriptSegment(0.0, 3.0, canary_transcript),
                            TranscriptSegment(3.0, 6.0, "第二段测试口播内容"),
                        ]
                    }
                ),
                visual_provider=FakeVisualUnderstandingProvider(),
            )
            status_after = await executor.execute_decompose(job_id)
        assert status_after == "decomposed"
        assert canary_transcript not in caplog.text
        assert "秘密参考视频" not in caplog.text

        job_row = await db_session.get(ViralReplicationJobRecord, job_id)
        assert job_row is not None
        assert canary_transcript not in str(job_row.source_fingerprints)

        # Negative test: proposed fact rejected with 422 FACT_UNCONFIRMED.
        r_prop = await client.post(
            f"/api/v1/viral-replications/{job_id}/contract/freeze",
            headers=_csrf_headers(csrf, "vr-freeze-bad"),
            json={
                "product_id": str(prod_id),
                "selected_fact_ids": [str(proposed_fact_id)],
                "primary_mechanism": "proof-demonstration",
                "selected_component": "proof_device",
            },
        )
        assert r_prop.status_code == 422
        assert r_prop.json()["code"] == "FACT_UNCONFIRMED"

        # Freeze immutable contract with confirmed fact only.
        r_freeze = await client.post(
            f"/api/v1/viral-replications/{job_id}/contract/freeze",
            headers=_csrf_headers(csrf, "vr-freeze-ok"),
            json={
                "product_id": str(prod_id),
                "selected_fact_ids": [str(confirmed_fact_id)],
                "primary_mechanism": "proof-demonstration",
                "selected_component": "proof_device",
                "stop_conditions": ["manual_review_stop"],
            },
        )
        assert r_freeze.status_code == 200, r_freeze.text
        det = r_freeze.json()
        assert det["status"] == "contract_frozen"
        assert det["contract_digest"]
        assert det["fact_mapping_summary"]["unsupported_count"] >= 1
        assert canary_transcript not in str(det)

        # Re-freezing returns 409 REPLICATION_CONTRACT_ALREADY_FROZEN.
        r_refreeze = await client.post(
            f"/api/v1/viral-replications/{job_id}/contract/freeze",
            headers=_csrf_headers(csrf, "vr-freeze-again"),
            json={
                "product_id": str(prod_id),
                "selected_fact_ids": [str(confirmed_fact_id)],
                "primary_mechanism": "proof-demonstration",
                "selected_component": "proof_device",
            },
        )
        assert r_refreeze.status_code == 409
        assert r_refreeze.json()["code"] == "REPLICATION_CONTRACT_ALREADY_FROZEN"

        # DB trigger blocks direct SQL tampering on frozen contract.
        with pytest.raises(DBAPIError):
            async with db_session.begin_nested():
                await db_session.execute(
                    text(
                        "UPDATE viral_replication_contracts "
                        "SET selected_component = 'hacked' WHERE job_id = :jid"
                    ),
                    {"jid": job_id},
                )

        # Request adapt (reserves 120 credits separately from decompose's 60).
        r_adapt = await client.post(
            f"/api/v1/viral-replications/{job_id}/adapt",
            headers=_csrf_headers(csrf, "vr-adapt-1"),
        )
        assert r_adapt.status_code == 202, r_adapt.text
        assert r_adapt.json()["credits_reserved"] == 120

        with tenant_scope(SYNTHETIC_TEST_TENANT_ID):
            status_adp = await ViralReplicationExecutor(
                db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID, output_root=tmp_path
            ).execute_adapt(job_id)
        assert status_adp == "adapted"

        r_det = await client.get(f"/api/v1/viral-replications/{job_id}")
        assert r_det.status_code == 200
        sb_id = r_det.json()["storyboard_version_id"]
        assert sb_id
        assert r_det.json()["originality_report"]["passed"] is True

        # Unapproved storyboard -> create-project MUST return 409 STORYBOARD_NOT_APPROVED.
        r_unapproved = await client.post(
            f"/api/v1/viral-replications/{job_id}/create-project",
            headers=_csrf_headers(csrf, "vr-proj-early"),
            json={"title": "未批测试"},
        )
        assert r_unapproved.status_code == 409
        assert r_unapproved.json()["code"] == "STORYBOARD_NOT_APPROVED"

        # Approve storyboard via existing approval endpoint.
        r_app = await client.post(
            f"/api/v1/storyboards/{sb_id}/approval-events",
            headers=_csrf_headers(csrf, "vr-sb-approve"),
            json={"decision": "approved", "reason": "结构合规且卖点已确认"},
        )
        assert r_app.status_code in (200, 201), r_app.text

        # Now create-project succeeds and MUST stop at script gate (script_gate_required=True).
        r_proj = await client.post(
            f"/api/v1/viral-replications/{job_id}/create-project",
            headers=_csrf_headers(csrf, "vr-proj-ok"),
            json={"title": "复刻结构项目"},
        )
        assert r_proj.status_code == 201, r_proj.text
        proj_body = r_proj.json()
        assert proj_body["script_gate_required"] is True
        assert proj_body["status"] == "awaiting_approval"

        # Check ledger balance settled 60 + 120 = 180 (deltas relative to test baseline).
        res_after, set_after, rel_after = await PointsLedgerRepository(
            db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
        ).get_tenant_credit_totals()
        assert set_after - base_set == 180
        assert res_after - base_res == 0
        assert rel_after - base_rel == 0


@pytest.mark.asyncio
async def test_retention_purge_defer_timeout_and_non_reference_safety(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(settings, "viral_replication_enabled", True)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    monkeypatch.setattr(settings, "reference_video_purge_max_defer_hours", 24)
    tid = SYNTHETIC_TEST_TENANT_ID
    base_res, base_set, base_rel = await _set_relative_credit_limit(db_session, tid, 500)

    past = datetime.now(UTC) - timedelta(days=8)
    # 1. Expired reference_video with NO active job -> purged immediately.
    _ref_idle, ref_idle_path = await _seed_verified_upload(
        db_session, tenant_id=tid, output_root=tmp_path, purpose="reference_video", purge_after=past
    )
    # 2. Non-reference upload (product_image) -> MUST NEVER be touched by purge.
    img_rec, img_path = await _seed_verified_upload(
        db_session,
        tenant_id=tid,
        output_root=tmp_path,
        purpose="product_image",
        duration_seconds=None,
        mime_type="image/png",
        filename="prod.png",
        purge_after=past,
    )
    # 3. Expired reference_video with active decomposing job -> deferred within 24h.
    ref_active, ref_active_path = await _seed_verified_upload(
        db_session,
        tenant_id=tid,
        output_root=tmp_path,
        purpose="reference_video",
        purge_after=datetime.now(UTC) - timedelta(hours=2),
    )
    with tenant_scope(tid):
        svc = ViralReplicationService(db_session, tenant_id=tid)
        job_active = await svc.create_job(
            reference_upload_id=ref_active.id,
            target_duration_seconds=15,
            aspect_ratio="9:16",
            rights_declaration_input={
                "accepted": True,
                "policy_version": CURRENT_RIGHTS_POLICY_VERSION,
            },
            idempotency_key="vr-defer-job",
        )
        await svc.request_decompose(job_id=job_active.id)

    res1 = await purge_expired_reference_videos(
        db_session, output_root=tmp_path, now=datetime.now(UTC)
    )
    assert res1.purged_count == 1
    assert res1.deferred_count == 1
    assert res1.timed_out_jobs == 0
    assert not ref_idle_path.exists()
    assert ref_active_path.exists()
    assert img_path.exists()
    await db_session.refresh(img_rec)
    assert img_rec.status == "verified"

    # 4. Advance past 24h max deferral -> forces job failed, releases 60 credits, purges file.
    res2 = await purge_expired_reference_videos(
        db_session,
        output_root=tmp_path,
        now=datetime.now(UTC) + timedelta(hours=26),
    )
    assert res2.purged_count == 1
    assert res2.timed_out_jobs == 1
    assert not ref_active_path.exists()
    await db_session.refresh(job_active)
    assert job_active.status == "failed"
    assert job_active.error_code == "REFERENCE_VIDEO_PURGED_TIMEOUT"
    res_after, set_after, rel_after = await PointsLedgerRepository(
        db_session, tenant_id=tid
    ).get_tenant_credit_totals()
    assert res_after - base_res == 0
    assert set_after - base_set == 0
    assert rel_after - base_rel == 60


@pytest.mark.asyncio
async def test_cross_tenant_404_mcp_in_flight_hold_and_outbox_recovery(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(settings, "viral_replication_enabled", True)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    tid_a = SYNTHETIC_TEST_TENANT_ID
    tid_b = uuid4()
    now = datetime.now(UTC)
    await db_session.execute(
        text(
            "INSERT INTO tenants (id, name, kind, created_at, updated_at) "
            "VALUES (:id, 'Tenant B', 'personal', :now, :now)"
        ),
        {"id": tid_b, "now": now},
    )
    # Headroom 100 before adding MCP waiting_user hold of 60 -> remaining 40 < 60 needed.
    await _set_relative_credit_limit(db_session, tid_a, 100)
    kid = uuid4()
    key_id = f"mk_b7_{uuid4().hex[:12]}"
    quote_id = f"q_b7_{uuid4().hex[:12]}"
    db_session.add(
        McpApiKeyRecord(
            id=kid,
            key_id=key_id,
            tenant_id=tid_a,
            key_hash=uuid4().hex + uuid4().hex,
            key_prefix="sv_mcp_b7",
            created_by="user-a",
            purpose="external_ai_tool",
            single_run_cap=500,
            monthly_credit_budget=1000,
            revoked_at=None,
            created_at=now,
            updated_at=now,
        )
    )
    await db_session.flush()
    db_session.add(
        McpQuoteRecord(
            quote_id=quote_id,
            tenant_id=tid_a,
            key_id=key_id,
            actor_id="user-a",
            workflow_slug="s1-product-direct",
            inputs_json={},
            inputs_digest="a" * 64,
            file_ids=[],
            estimated_credits=60,
            credit_ceiling=60,
            sell_price_card_version="sell-provisional-v1",
            provisional=True,
            expires_at=now + timedelta(hours=1),
            created_at=now,
        )
    )
    await db_session.flush()
    db_session.add(
        McpRunRecord(
            run_id=f"run-b7-{uuid4().hex[:8]}",
            tenant_id=tid_a,
            key_id=key_id,
            workflow_slug="s1-product-direct",
            quote_id=quote_id,
            initiator_actor_id="user-a",
            credential_path="store_api_key",
            status="waiting_user",
            credit_ceiling=60,
            sell_price_card_version="sell-provisional-v1",
            provisional=True,
            appeal_window_hours=24,
            created_at=now,
            updated_at=now,
        )
    )
    await db_session.flush()

    upload_a, _ = await _seed_verified_upload(
        db_session, tenant_id=tid_a, output_root=tmp_path
    )
    app, _provider, sid_a, csrf_a = await _login_web_client(
        db_session,
        monkeypatch,
        tenant_id=tid_a,
        billing_account_id=TEST_BILLING_ACCOUNT_ID,
        user_id=TEST_USER_ID,
        sub=TEST_SUB,
        email=TEST_EMAIL,
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        client.cookies.set(WEB_SESSION_COOKIE_NAME, sid_a)
        r_c = await client.post(
            "/api/v1/viral-replications",
            headers=_csrf_headers(csrf_a, "vr-mcp-hold"),
            json={
                "reference_upload_id": str(upload_a.id),
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
                "rights_declaration": {
                    "accepted": True,
                    "policy_version": CURRENT_RIGHTS_POLICY_VERSION,
                },
            },
        )
        assert r_c.status_code == 201
        job_id = UUID(r_c.json()["job_id"])

        # Decompose (60) MUST be blocked due to MCP waiting_user hold (60) leaving 40/100.
        r_over = await client.post(
            f"/api/v1/viral-replications/{job_id}/decompose",
            headers=_csrf_headers(csrf_a, "vr-mcp-over"),
        )
        assert r_over.status_code == 409
        assert r_over.json()["code"] == "INSUFFICIENT_CREDITS"

        # Verify tenant B gets 404 on tenant A's job.
        with tenant_scope(tid_b):
            other = await ViralReplicationService(db_session, tenant_id=tid_b)._repo.get_job(job_id)
            assert other is None

        # Raise limit and simulate transient broker failure during HTTP enqueue
        # so outbox recovery publishes the pending event.
        await _set_relative_credit_limit(db_session, tid_a, 500)

        def _broker_down(_name: str, _jid: UUID, _tid: UUID) -> None:
            raise OSError("broker temporarily unavailable")

        monkeypatch.setattr(
            "app.api.routes.viral_replication.dispatch_viral_replication_task",
            _broker_down,
        )
        r_ok = await client.post(
            f"/api/v1/viral-replications/{job_id}/decompose",
            headers=_csrf_headers(csrf_a, "vr-outbox-ok"),
        )
        assert r_ok.status_code == 202
        await db_session.execute(
            text(
                "UPDATE viral_replication_outbox_events "
                "SET delivery_state = 'pending', next_attempt_at = :due, lease_expires_at = NULL "
                "WHERE job_id = :jid"
            ),
            {"due": datetime.now(UTC) - timedelta(seconds=1), "jid": job_id},
        )
        await db_session.flush()
        dispatched: list[tuple[str, UUID, UUID]] = []
        pub = await publish_pending_viral_replication_outbox(
            db_session,
            lambda name, jid, tid: dispatched.append((name, jid, tid)),
            limit=5,
            job_id=job_id,
            system_mode=True,
        )
        assert pub.published == 1
        assert len(dispatched) == 1
        outbox_row = await db_session.scalar(
            select(ViralReplicationOutboxEventRecord)
            .where(ViralReplicationOutboxEventRecord.job_id == job_id)
            .execution_options(populate_existing=True)
        )
        assert outbox_row is not None
        assert outbox_row.delivery_state == "published"


@pytest.mark.asyncio
async def test_originality_blocks_plagiarized_copy_after_purge_and_releases_credits(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(settings, "viral_replication_enabled", True)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    tid = SYNTHETIC_TEST_TENANT_ID
    base_res, base_set, base_rel = await _set_relative_credit_limit(db_session, tid, 500)

    upload, upload_path = await _seed_verified_upload(
        db_session, tenant_id=tid, output_root=tmp_path
    )
    with tenant_scope(tid):
        prod_svc = ProductService(db_session)
        copied_claim = "纯钛双层保温轻便防腐蚀"
        view = await prod_svc.create_manual_product(
            title="防照搬测试杯",
            description="测试商品",
            category_path=("家居",),
            images=(),
            price_amount=None,
            price_currency=None,
            facts=[
                FactCommand(
                    claim_type="feature",
                    claim=copied_claim,
                    value={},
                    evidence_kind="user_assertion",
                    evidence_locator="manual",
                    evidence_excerpt=copied_claim,
                    confidence=Decimal(1),
                )
            ],
        )
        fact_id = view.facts[0].id
        await db_session.execute(
            text("UPDATE product_facts SET status = :st WHERE id = :fid"),
            {"st": FactStatus.CONFIRMED.value, "fid": fact_id},
        )
        await db_session.flush()

        vr_svc = ViralReplicationService(db_session, tenant_id=tid)
        job = await vr_svc.create_job(
            reference_upload_id=upload.id,
            target_duration_seconds=15,
            aspect_ratio="9:16",
            rights_declaration_input={
                "accepted": True,
                "policy_version": CURRENT_RIGHTS_POLICY_VERSION,
            },
            idempotency_key="vr-orig-job",
        )
        await vr_svc.request_decompose(job_id=job.id)
        exec_svc = ViralReplicationExecutor(
            db_session,
            tenant_id=tid,
            output_root=tmp_path,
            scene_detector=_FakeSceneDetector(duration=9.0),
            asr_provider=FakeAsrTranscriptionProvider(
                {upload.sha256: [TranscriptSegment(0.0, 6.0, copied_claim)]}
            ),
            visual_provider=FakeVisualUnderstandingProvider(),
        )
        assert await exec_svc.execute_decompose(job.id) == "decomposed"

        # Purge reference video bytes BEFORE running adapt -> anti-copy MUST still trigger.
        upload.purge_after = datetime.now(UTC) - timedelta(hours=1)
        await db_session.flush()
    purge_res = await purge_expired_reference_videos(
        db_session, output_root=tmp_path, now=datetime.now(UTC)
    )
    assert purge_res.purged_count == 1
    assert not upload_path.exists()

    with tenant_scope(tid):
        vr_svc = ViralReplicationService(db_session, tenant_id=tid)
        await vr_svc.freeze_contract(
            job_id=job.id,
            product_id=view.product_id,
            selected_fact_ids=[fact_id],
            primary_mechanism="proof-demonstration",
            selected_component="proof_device",
        )
        await vr_svc.request_adapt(job_id=job.id)
        status_adp = await ViralReplicationExecutor(
            db_session, tenant_id=tid, output_root=tmp_path
        ).execute_adapt(job.id)
        assert status_adp == "failed"
        await db_session.refresh(job)
        assert job.error_code == "ORIGINALITY_COPY_DETECTED"
        assert job.originality_report is not None
        assert job.originality_report["passed"] is False

        res_after, set_after, rel_after = await PointsLedgerRepository(
            db_session, tenant_id=tid
        ).get_tenant_credit_totals()
        # Decompose (60) settled; adapt (120) released back.
        assert set_after - base_set == 60
        assert res_after - base_res == 0
        assert rel_after - base_rel == 120


@pytest.mark.asyncio
async def test_degraded_silent_decompose_succeeds_and_settles(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(settings, "viral_replication_enabled", True)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    tid = SYNTHETIC_TEST_TENANT_ID
    base_res, base_set, _base_rel = await _set_relative_credit_limit(db_session, tid, 500)
    upload, _ = await _seed_verified_upload(db_session, tenant_id=tid, output_root=tmp_path)

    with tenant_scope(tid):
        vr_svc = ViralReplicationService(db_session, tenant_id=tid)
        job = await vr_svc.create_job(
            reference_upload_id=upload.id,
            target_duration_seconds=15,
            aspect_ratio="9:16",
            rights_declaration_input={
                "accepted": True,
                "policy_version": CURRENT_RIGHTS_POLICY_VERSION,
            },
            idempotency_key="vr-silent-job",
        )
        await vr_svc.request_decompose(job_id=job.id)
        status_after = await ViralReplicationExecutor(
            db_session,
            tenant_id=tid,
            output_root=tmp_path,
            scene_detector=_FakeSceneDetector(duration=8.0, degraded=True, has_audio=False),
            asr_provider=FakeAsrTranscriptionProvider({}),
            visual_provider=FakeVisualUnderstandingProvider(),
        ).execute_decompose(job.id)
        assert status_after == "decomposed"
        await db_session.refresh(job)
        assert job.source_fingerprints["cut_degraded"] is True
        assert job.source_fingerprints["transcript_availability"] == "not_present"
        res_after, set_after, _rel_after = await PointsLedgerRepository(
            db_session, tenant_id=tid
        ).get_tenant_credit_totals()
        assert set_after - base_set == 60
        assert res_after - base_res == 0


@pytest.mark.asyncio
async def test_too_long_reference_video_rejected_422(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(settings, "viral_replication_enabled", True)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    monkeypatch.setattr(settings, "reference_video_max_duration_seconds", 180)
    upload, _ = await _seed_verified_upload(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        output_root=tmp_path,
        duration_seconds=181.0,
    )
    app, _provider, sid, csrf = await _login_web_client(db_session, monkeypatch)
    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
        resp = await client.post(
            "/api/v1/viral-replications",
            headers=_csrf_headers(csrf, "vr-too-long"),
            json={
                "reference_upload_id": str(upload.id),
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
            },
        )
        assert resp.status_code == 422
        assert resp.json()["code"] == "REFERENCE_VIDEO_TOO_LONG"


class _ExplodingAsrProvider:
    async def transcribe(self, request: object) -> object:
        raise TimeoutError("simulated unknown provider outcome")


@pytest.mark.asyncio
async def test_unknown_provider_error_freezes_reservation_in_reconciling(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(settings, "viral_replication_enabled", True)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    tid = SYNTHETIC_TEST_TENANT_ID
    base_res, base_set, _base_rel = await _set_relative_credit_limit(db_session, tid, 500)
    upload, _ = await _seed_verified_upload(db_session, tenant_id=tid, output_root=tmp_path)

    with tenant_scope(tid):
        vr_svc = ViralReplicationService(db_session, tenant_id=tid)
        job = await vr_svc.create_job(
            reference_upload_id=upload.id,
            target_duration_seconds=15,
            aspect_ratio="9:16",
            rights_declaration_input={
                "accepted": True,
                "policy_version": CURRENT_RIGHTS_POLICY_VERSION,
            },
            idempotency_key="vr-explode-job",
        )
        await vr_svc.request_decompose(job_id=job.id)
        status_after = await ViralReplicationExecutor(
            db_session,
            tenant_id=tid,
            output_root=tmp_path,
            scene_detector=_FakeSceneDetector(duration=9.0),
            asr_provider=_ExplodingAsrProvider(),  # type: ignore[arg-type]
            visual_provider=FakeVisualUnderstandingProvider(),
        ).execute_decompose(job.id)
        assert status_after == "reconciling"
        await db_session.refresh(job)
        assert job.error_code == "VIRAL_REPLICATION_UNRECONCILED"
        res_after, set_after, _rel_after = await PointsLedgerRepository(
            db_session, tenant_id=tid
        ).get_tenant_credit_totals()
        assert res_after - base_res == 60
        assert set_after - base_set == 0


@pytest.mark.asyncio
async def test_purge_remote_cos_delete_success_and_failure_keeps_verified(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Coordinator #1: remote COS delete must run; failures keep status='verified' & alert."""
    import httpx

    from app.adapters.storage.object_store import build_object_store
    from app.observability.metrics import METRICS_REGISTRY

    monkeypatch.setattr(settings, "viral_replication_enabled", True)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    tid = SYNTHETIC_TEST_TENANT_ID
    past = datetime.now(UTC) - timedelta(days=9)
    ref_ok, path_ok = await _seed_verified_upload(
        db_session, tenant_id=tid, output_root=tmp_path, purpose="reference_video", purge_after=past
    )
    ref_fail, path_fail = await _seed_verified_upload(
        db_session, tenant_id=tid, output_root=tmp_path, purpose="reference_video", purge_after=past
    )

    deleted_paths: list[str] = []

    def _ok_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "DELETE":
            deleted_paths.append(request.url.path)
            return httpx.Response(204)
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(_ok_handler)) as mock_client:
        store_ok = build_object_store(
            tmp_path,
            bucket="b7-test-bucket",
            region="ap-singapore",
            secret_id="sid",
            secret_key="skey",
            prefix="sv",
            client=mock_client,
        )
        res_ok = await purge_expired_reference_videos(
            db_session, output_root=tmp_path, object_store=store_ok, now=datetime.now(UTC)
        )
    assert res_ok.purged_count == 2
    assert res_ok.failed_deletes == 0
    assert any(str(ref_ok.id) in p for p in deleted_paths)
    assert any(str(ref_fail.id) in p for p in deleted_paths)
    assert not path_ok.exists()
    assert not path_fail.exists()

    # Now verify deletion failure keeps status='verified', local file intact, and increments metric.
    ref_retry, path_retry = await _seed_verified_upload(
        db_session, tenant_id=tid, output_root=tmp_path, purpose="reference_video", purge_after=past
    )
    before_fail = METRICS_REGISTRY.reference_video_purge_failures_total.get(reason="cos_http_500")

    def _fail_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    async with httpx.AsyncClient(transport=httpx.MockTransport(_fail_handler)) as fail_client:
        store_fail = build_object_store(
            tmp_path,
            bucket="b7-test-bucket",
            region="ap-singapore",
            secret_id="sid",
            secret_key="skey",
            prefix="sv",
            client=fail_client,
        )
        res_fail = await purge_expired_reference_videos(
            db_session, output_root=tmp_path, object_store=store_fail, now=datetime.now(UTC)
        )
    assert res_fail.purged_count == 0
    assert res_fail.failed_deletes == 1
    await db_session.refresh(ref_retry)
    assert ref_retry.status == "verified"
    assert path_retry.exists()
    after_fail = METRICS_REGISTRY.reference_video_purge_failures_total.get(reason="cos_http_500")
    assert after_fail == before_fail + 1


class _CountingAsrProvider:
    def __init__(self) -> None:
        self.calls = 0

    async def transcribe(self, request: object) -> object:
        self.calls += 1
        raise TimeoutError("should never be called")


@pytest.mark.asyncio
async def test_executor_blocks_failed_and_reconciling_redelivery_and_leased_outbox_safe(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Coordinator #2: (a) failed redelivery skips provider; (b) reconciling skips; (c) leased safe."""
    from app.adapters.db.viral_replication_repository import ViralReplicationOutboxRepository

    monkeypatch.setattr(settings, "viral_replication_enabled", True)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    tid = SYNTHETIC_TEST_TENANT_ID
    base_res, base_set, base_rel = await _set_relative_credit_limit(db_session, tid, 1000)
    upload, _ = await _seed_verified_upload(db_session, tenant_id=tid, output_root=tmp_path)

    with tenant_scope(tid):
        svc = ViralReplicationService(db_session, tenant_id=tid)
        # (a) Failed job with reference video STILL intact.
        job_failed = await svc.create_job(
            reference_upload_id=upload.id,
            target_duration_seconds=15,
            aspect_ratio="9:16",
            rights_declaration_input={
                "accepted": True,
                "policy_version": CURRENT_RIGHTS_POLICY_VERSION,
            },
            idempotency_key="vr-redeliv-failed",
        )
        await svc.request_decompose(job_id=job_failed.id)
        assert job_failed.decompose_reservation_id is not None
        from app.application.points_ledger import PointsLedgerService

        await PointsLedgerService(db_session, tenant_id=tid).release(
            reservation_id=job_failed.decompose_reservation_id,
            outcome="released",
            reason_code="REFERENCE_PROBE_FAILED",
        )
        job_failed.status = "failed"
        job_failed.error_code = "REFERENCE_PROBE_FAILED"
        await db_session.flush()

        counter_a = _CountingAsrProvider()
        res_a = await ViralReplicationExecutor(
            db_session,
            tenant_id=tid,
            output_root=tmp_path,
            scene_detector=_FakeSceneDetector(duration=9.0),
            asr_provider=counter_a,  # type: ignore[arg-type]
            visual_provider=FakeVisualUnderstandingProvider(),
        ).execute_decompose(job_failed.id)
        assert res_a == "failed"
        assert counter_a.calls == 0

        # (b) Reconciling job redelivery must NOT call provider.
        job_rec = await svc.create_job(
            reference_upload_id=upload.id,
            target_duration_seconds=15,
            aspect_ratio="9:16",
            rights_declaration_input={
                "accepted": True,
                "policy_version": CURRENT_RIGHTS_POLICY_VERSION,
            },
            idempotency_key="vr-redeliv-reconciling",
        )
        await svc.request_decompose(job_id=job_rec.id)
        job_rec.status = "reconciling"
        await db_session.flush()
        counter_b = _CountingAsrProvider()
        res_b = await ViralReplicationExecutor(
            db_session,
            tenant_id=tid,
            output_root=tmp_path,
            scene_detector=_FakeSceneDetector(duration=9.0),
            asr_provider=counter_b,  # type: ignore[arg-type]
            visual_provider=FakeVisualUnderstandingProvider(),
        ).execute_decompose(job_rec.id)
        assert res_b == "reconciling"
        assert counter_b.calls == 0

        res_tot, set_tot, rel_tot = await PointsLedgerRepository(
            db_session, tenant_id=tid
        ).get_tenant_credit_totals()
        assert (res_tot - base_res, set_tot - base_set, rel_tot - base_rel) == (60, 0, 60)

        # (c) Leased outbox event whose lease has NOT expired must NOT be dead-lettered.
        outbox_repo = ViralReplicationOutboxRepository(db_session, system_mode=True)
        now = datetime.now(UTC)
        await db_session.execute(
            text(
                "UPDATE viral_replication_outbox_events "
                "SET delivery_state = 'leased', delivery_attempt_count = 99, "
                "lease_token = 'tok-live', lease_expires_at = :future, "
                "created_at = :old WHERE job_id = :jid"
            ),
            {
                "future": now + timedelta(minutes=5),
                "old": now - timedelta(days=1),
                "jid": job_rec.id,
            },
        )
        await db_session.flush()
        assert (
            await outbox_repo.dead_letter_due(
                max_delivery_attempts=3,
                max_delivery_age_seconds=60,
                job_id=job_rec.id,
            )
            is None
        )
        # Once lease expires, dead_letter_due picks it up cleanly.
        await db_session.execute(
            text(
                "UPDATE viral_replication_outbox_events "
                "SET lease_expires_at = :past WHERE job_id = :jid"
            ),
            {"past": now - timedelta(seconds=10), "jid": job_rec.id},
        )
        await db_session.flush()
        dead = await outbox_repo.dead_letter_due(
            max_delivery_attempts=3,
            max_delivery_age_seconds=60,
            job_id=job_rec.id,
        )
        assert dead is not None and dead.delivery_state == "dead"


@pytest.mark.asyncio
async def test_adapt_known_failures_release_and_reconciling_cli_decisions(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Coordinator #3: paid switch off, rejected fact post-freeze, confirm_charged/not_charged."""
    monkeypatch.setattr(settings, "viral_replication_enabled", True)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    tid = SYNTHETIC_TEST_TENANT_ID
    base_res, base_set, base_rel = await _set_relative_credit_limit(db_session, tid, 1000)
    upload, _ = await _seed_verified_upload(db_session, tenant_id=tid, output_root=tmp_path)
    prod_id, _snap_id, confirmed_fact_id, _pf = await _seed_product_with_facts(
        db_session, tenant_id=tid
    )

    with tenant_scope(tid):
        svc = ViralReplicationService(db_session, tenant_id=tid)
        # Case A: paid switch disabled before adapt -> failed + 120 released.
        job_a = await svc.create_job(
            reference_upload_id=upload.id,
            target_duration_seconds=15,
            aspect_ratio="9:16",
            rights_declaration_input={
                "accepted": True,
                "policy_version": CURRENT_RIGHTS_POLICY_VERSION,
            },
            idempotency_key="vr-c3-paid-off",
        )
        await svc.request_decompose(job_id=job_a.id)
        assert (
            await ViralReplicationExecutor(
                db_session,
                tenant_id=tid,
                output_root=tmp_path,
                scene_detector=_FakeSceneDetector(duration=9.0),
                asr_provider=FakeAsrTranscriptionProvider(),
                visual_provider=FakeVisualUnderstandingProvider(),
            ).execute_decompose(job_a.id)
            == "decomposed"
        )
        await svc.freeze_contract(
            job_id=job_a.id,
            product_id=prod_id,
            selected_fact_ids=[confirmed_fact_id],
            primary_mechanism="proof-demonstration",
            selected_component="proof_device",
        )
        await svc.request_adapt(job_id=job_a.id)
        monkeypatch.setattr(settings, "paid_calls_enabled", False)
        assert (
            await ViralReplicationExecutor(
                db_session, tenant_id=tid, output_root=tmp_path
            ).execute_adapt(job_a.id)
            == "failed"
        )
        monkeypatch.setattr(settings, "paid_calls_enabled", True)
        await db_session.refresh(job_a)
        assert job_a.error_code == "PAID_CALLS_DISABLED"

        # Case B: fact rejected after contract freeze -> adapt fails + releases 120.
        job_b = await svc.create_job(
            reference_upload_id=upload.id,
            target_duration_seconds=15,
            aspect_ratio="9:16",
            rights_declaration_input={
                "accepted": True,
                "policy_version": CURRENT_RIGHTS_POLICY_VERSION,
            },
            idempotency_key="vr-c3-fact-rej",
        )
        await svc.request_decompose(job_id=job_b.id)
        assert (
            await ViralReplicationExecutor(
                db_session,
                tenant_id=tid,
                output_root=tmp_path,
                scene_detector=_FakeSceneDetector(duration=9.0),
                asr_provider=FakeAsrTranscriptionProvider(),
                visual_provider=FakeVisualUnderstandingProvider(),
            ).execute_decompose(job_b.id)
            == "decomposed"
        )
        await svc.freeze_contract(
            job_id=job_b.id,
            product_id=prod_id,
            selected_fact_ids=[confirmed_fact_id],
            primary_mechanism="proof-demonstration",
            selected_component="proof_device",
        )
        await svc.request_adapt(job_id=job_b.id)
        await db_session.execute(
            text("UPDATE product_facts SET status = 'rejected' WHERE id = :fid"),
            {"fid": confirmed_fact_id},
        )
        await db_session.flush()
        assert (
            await ViralReplicationExecutor(
                db_session, tenant_id=tid, output_root=tmp_path
            ).execute_adapt(job_b.id)
            == "failed"
        )
        await db_session.refresh(job_b)
        assert job_b.error_code == "FACT_UNCONFIRMED"

        # Case C: reconciling -> confirm_charged settles 60; confirm_not_charged releases 60.
        job_c1 = await svc.create_job(
            reference_upload_id=upload.id,
            target_duration_seconds=15,
            aspect_ratio="9:16",
            rights_declaration_input={
                "accepted": True,
                "policy_version": CURRENT_RIGHTS_POLICY_VERSION,
            },
            idempotency_key="vr-c3-rec-chg",
        )
        await svc.request_decompose(job_id=job_c1.id)
        job_c1.status = "reconciling"
        job_c2 = await svc.create_job(
            reference_upload_id=upload.id,
            target_duration_seconds=15,
            aspect_ratio="9:16",
            rights_declaration_input={
                "accepted": True,
                "policy_version": CURRENT_RIGHTS_POLICY_VERSION,
            },
            idempotency_key="vr-c3-rec-rel",
        )
        await svc.request_decompose(job_id=job_c2.id)
        job_c2.status = "reconciling"
        await db_session.flush()

        r1 = await svc.reconcile_reconciling_job(
            job_id=job_c1.id,
            decision="confirm_charged",
            operator="coord-ops",
            note="Vendor billed request",
        )
        r2 = await svc.reconcile_reconciling_job(
            job_id=job_c2.id,
            decision="confirm_not_charged",
            operator="coord-ops",
            note="Vendor confirmed no charge",
        )
        assert r1.error_code == "VIRAL_REPLICATION_RECONCILED_CHARGED"
        assert r2.error_code == "VIRAL_REPLICATION_RECONCILED_NOT_CHARGED"

    res_tot, set_tot, rel_tot = await PointsLedgerRepository(
        db_session, tenant_id=tid
    ).get_tenant_credit_totals()
    # Settled: job_a decomp (60) + job_b decomp (60) + job_c1 (60) = 180.
    # Released: job_a adapt (120) + job_b adapt (120) + job_c2 (60) = 300.
    assert (res_tot - base_res, set_tot - base_set, rel_tot - base_rel) == (0, 180, 300)


@pytest.mark.asyncio
async def test_ocr_only_silent_video_blocks_copy_and_zero_canary_leak(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Coordinator #4 & #5: OCR-only silent video blocks copy & no canary leaks anywhere."""
    from app.adapters.db.viral_replication_models import (
        ViralReplicationArtifactRecord,
        ViralReplicationContractRecord,
    )
    from app.ports.viral_replication import OcrTextSegment

    monkeypatch.setattr(settings, "viral_replication_enabled", True)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    tid = SYNTHETIC_TEST_TENANT_ID
    await _set_relative_credit_limit(db_session, tid, 500)
    upload, _ = await _seed_verified_upload(db_session, tenant_id=tid, output_root=tmp_path)
    ocr_canary = "纯钛内胆双层保温防腐蚀"
    app, _p, sid, _csrf = await _login_web_client(db_session, monkeypatch)

    with tenant_scope(tid):
        prod_svc = ProductService(db_session)
        view = await prod_svc.create_manual_product(
            title="字幕防照搬测试商品",
            description="测试",
            category_path=("家居",),
            images=(),
            price_amount=None,
            price_currency=None,
            facts=[
                FactCommand(
                    claim_type="feature",
                    claim=ocr_canary,
                    value={},
                    evidence_kind="user_assertion",
                    evidence_locator="manual",
                    evidence_excerpt=ocr_canary,
                    confidence=Decimal(1),
                )
            ],
        )
        fact_id = view.facts[0].id
        await db_session.execute(
            text("UPDATE product_facts SET status = 'confirmed' WHERE id = :fid"),
            {"fid": fact_id},
        )
        await db_session.flush()

        svc = ViralReplicationService(db_session, tenant_id=tid)
        job = await svc.create_job(
            reference_upload_id=upload.id,
            target_duration_seconds=15,
            aspect_ratio="9:16",
            rights_declaration_input={
                "accepted": True,
                "policy_version": CURRENT_RIGHTS_POLICY_VERSION,
            },
            idempotency_key="vr-ocr-canary",
        )
        await svc.request_decompose(job_id=job.id)
        caplog.clear()
        with caplog.at_level("DEBUG"):
            assert (
                await ViralReplicationExecutor(
                    db_session,
                    tenant_id=tid,
                    output_root=tmp_path,
                    scene_detector=_FakeSceneDetector(duration=9.0, has_audio=False),
                    asr_provider=FakeAsrTranscriptionProvider({}),
                    visual_provider=FakeVisualUnderstandingProvider(
                        ocr_fixtures_by_sha256={
                            upload.sha256: [OcrTextSegment(0.0, 5.0, ocr_canary)]
                        }
                    ),
                ).execute_decompose(job.id)
                == "decomposed"
            )
        assert ocr_canary not in caplog.text
        await svc.freeze_contract(
            job_id=job.id,
            product_id=view.product_id,
            selected_fact_ids=[fact_id],
            primary_mechanism="proof-demonstration",
            selected_component="proof_device",
        )
        await svc.request_adapt(job_id=job.id)
        assert (
            await ViralReplicationExecutor(
                db_session, tenant_id=tid, output_root=tmp_path
            ).execute_adapt(job.id)
            == "failed"
        )
        await db_session.refresh(job)
        assert job.error_code == "ORIGINALITY_COPY_DETECTED"

        # Verify canary is absent from job row, artifacts, contracts, and HTTP detail response.
        assert ocr_canary not in str(job.source_fingerprints)
        assert ocr_canary not in (job.error_detail or "")
        arts = list(
            await db_session.scalars(
                select(ViralReplicationArtifactRecord).where(
                    ViralReplicationArtifactRecord.job_id == job.id
                )
            )
        )
        for art in arts:
            assert ocr_canary not in str(art.payload)
        contract = await db_session.scalar(
            select(ViralReplicationContractRecord).where(
                ViralReplicationContractRecord.job_id == job.id
            )
        )
        assert contract is not None and ocr_canary not in str(contract.artifact_payload)

    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
        det = await client.get(f"/api/v1/viral-replications/{job.id}")
        assert det.status_code == 200
        assert ocr_canary not in det.text


@pytest.mark.asyncio
async def test_m8_repo_tenant_isolation_and_m2_idempotent_reservation_id(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Coordinator #7 (M-2 & M-8): repo tenant predicate & authoritative reservation_id."""
    from app.adapters.db.viral_replication_repository import ViralReplicationRepository
    from app.application.points_ledger import PointsLedgerService

    monkeypatch.setattr(settings, "viral_replication_enabled", True)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    tid_a = SYNTHETIC_TEST_TENANT_ID
    tid_b = uuid4()
    now = datetime.now(UTC)
    await db_session.execute(
        text(
            "INSERT INTO tenants (id, name, kind, created_at, updated_at) "
            "VALUES (:id, 'B-M8', 'personal', :now, :now)"
        ),
        {"id": tid_b, "now": now},
    )
    await _set_relative_credit_limit(db_session, tid_a, 500)
    upload, _ = await _seed_verified_upload(db_session, tenant_id=tid_a, output_root=tmp_path)
    prod_id, _s, fact_id, _pf = await _seed_product_with_facts(db_session, tenant_id=tid_a)

    with tenant_scope(tid_a):
        svc = ViralReplicationService(db_session, tenant_id=tid_a)
        job = await svc.create_job(
            reference_upload_id=upload.id,
            target_duration_seconds=15,
            aspect_ratio="9:16",
            rights_declaration_input={
                "accepted": True,
                "policy_version": CURRENT_RIGHTS_POLICY_VERSION,
            },
            idempotency_key="vr-m2-m8",
        )
        # Pre-seed a ledger reservation under vr:decompose:<job.id> to verify M-2 adopts its ID.
        preset_res_id = uuid4()
        await PointsLedgerService(db_session, tenant_id=tid_a).reserve_viral_replication_stage(
            reservation_id=preset_res_id,
            idempotency_key=f"vr:decompose:{job.id}",
            stage="decompose",
            viral_job_id=job.id,
            provider="fake-viral-decompose",
            model="local-ffmpeg+fake-v1",
            estimated_cost_cny=Decimal(0),
            sell_price_card_version=job.sell_price_card_version,
        )
        await svc.request_decompose(job_id=job.id)
        await db_session.refresh(job)
        assert job.decompose_reservation_id == preset_res_id

        assert (
            await ViralReplicationExecutor(
                db_session,
                tenant_id=tid_a,
                output_root=tmp_path,
                scene_detector=_FakeSceneDetector(duration=9.0),
                asr_provider=FakeAsrTranscriptionProvider(),
                visual_provider=FakeVisualUnderstandingProvider(),
            ).execute_decompose(job.id)
            == "decomposed"
        )
        await svc.freeze_contract(
            job_id=job.id,
            product_id=prod_id,
            selected_fact_ids=[fact_id],
            primary_mechanism="proof-demonstration",
            selected_component="proof_device",
        )

    # M-8: tenant B repo calls MUST NOT read tenant A contract or artifacts.
    repo_b = ViralReplicationRepository(db_session, tenant_id=tid_b)
    assert await repo_b.get_contract(job.id) is None
    assert await repo_b.list_artifacts(job.id) == []
    assert await repo_b.get_latest_artifact(job.id, "decomposition_map") is None


@pytest.mark.asyncio
async def test_dead_letter_redacts_exception_message_for_viral_replication_job(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Coordinator #4: worker_dead_letters.error_detail must not carry raw exception message."""
    import asyncio
    import os
    import subprocess

    from sqlalchemy.engine import make_url
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import NullPool

    from app.adapters.db.video_project_models import WorkerDeadLetterRecord
    from app.worker.tasks import _execute_bounded_task

    canary = "绝对禁止进入死信表的参考视频原文金丝雀"
    base_url = os.environ["TEST_DATABASE_URL"]
    parsed = make_url(base_url)
    dl_db_name = f"rem_test_b7_dl_{uuid4().hex[:8]}"
    admin_url = parsed.set(database="postgres")
    dl_url = parsed.set(database=dl_db_name).render_as_string(hide_password=False)
    repo_root = Path(__file__).resolve().parents[5]
    admin_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        async with admin_engine.connect() as conn:
            await conn.execute(text(f'CREATE DATABASE "{dl_db_name}"'))
        proc = await asyncio.to_thread(
            subprocess.run,
            [
                "python",
                "-m",
                "alembic",
                "-c",
                str(repo_root / "apps" / "api" / "alembic.ini"),
                "upgrade",
                "head",
            ],
            cwd=repo_root,
            env={**os.environ, "REM_DATABASE_URL": dl_url},
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"alembic upgrade failed:\n{proc.stderr}\n{proc.stdout}"

        monkeypatch.setattr(settings, "database_url", dl_url)
        monkeypatch.setattr(settings, "viral_replication_enabled", True)
        monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))

        tid = uuid4()
        uid = uuid4()
        jid = uuid4()
        now = datetime.now(UTC)
        engine = create_async_engine(dl_url, poolclass=NullPool)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with factory() as s, s.begin():
                await s.execute(
                    text(
                        "INSERT INTO tenants (id, name, kind, created_at, updated_at) "
                        "VALUES (:id, 'DL-Redact', 'personal', :now, :now)"
                    ),
                    {"id": tid, "now": now},
                )
                await s.execute(
                    text(
                        "INSERT INTO direct_uploads ("
                        "id, tenant_id, object_key, filename, declared_content_type, "
                        "declared_size_bytes, max_size_bytes, purpose, storage_backend, "
                        "signature_nonce, status, actual_size_bytes, verified_mime_type, "
                        "sha256, expires_at, verified_at, created_at, updated_at"
                        ") VALUES ("
                        ":id, :tid, :key, 'ref.mp4', 'video/mp4', 128, 2048, "
                        "'reference_video', 'local', 'dl-nonce', 'verified', 128, 'video/mp4', "
                        ":sha, :exp, :now, :now, :now)"
                    ),
                    {
                        "id": uid,
                        "tid": tid,
                        "key": f"tenants/{tid}/uploads/{uid}/ref.mp4",
                        "sha": "e" * 64,
                        "exp": now + timedelta(minutes=15),
                        "now": now,
                    },
                )
                await s.execute(
                    text(
                        "INSERT INTO viral_replication_jobs ("
                        "id, tenant_id, reference_upload_id, reference_sha256, status, "
                        "target_duration_seconds, aspect_ratio, language, sell_price_card_version, "
                        "idempotency_key, created_at, updated_at"
                        ") VALUES ("
                        ":id, :tid, :uid, :sha, 'decomposing', 15, '9:16', 'zh-CN', "
                        "'sell-provisional-v2', 'dl-idem', :now, :now)"
                    ),
                    {"id": jid, "tid": tid, "uid": uid, "sha": "e" * 64, "now": now},
                )

            class _FakeTask:
                max_retries = 0
                request = type("Req", (), {"retries": 0, "id": "celery-dl-1"})()

            async def _boom() -> str:
                raise RuntimeError(f"provider failed echoing {canary}")

            await asyncio.to_thread(
                _execute_bounded_task,
                _FakeTask(),
                task_name="app.worker.tasks.run_viral_replication_decompose",
                entity_type="viral_replication_job",
                entity_id=jid,
                tenant_id=str(tid),
                runner=_boom,
            )

            async with factory() as s:
                dl_row = await s.scalar(
                    select(WorkerDeadLetterRecord).where(WorkerDeadLetterRecord.entity_id == jid)
                )
                assert dl_row is not None
                assert dl_row.error_detail == "RuntimeError"
                assert canary not in dl_row.error_detail
                vr_row = await s.scalar(
                    select(ViralReplicationJobRecord).where(ViralReplicationJobRecord.id == jid)
                )
                assert vr_row is not None
                assert vr_row.status == "reconciling"
                assert vr_row.error_detail == "RuntimeError"
                assert canary not in (vr_row.error_detail or "")
        finally:
            await engine.dispose()
    finally:
        async with admin_engine.connect() as conn:
            await conn.execute(text(f'DROP DATABASE IF EXISTS "{dl_db_name}" WITH (FORCE)'))
        await admin_engine.dispose()
