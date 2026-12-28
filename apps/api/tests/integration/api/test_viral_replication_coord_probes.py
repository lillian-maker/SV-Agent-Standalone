"""Permanent coordinator acceptance probes for B7 viral replication (AD-10)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.tenant_guard import TENANT_SESSION_INFO_KEY, tenant_scope
from app.adapters.db.viral_replication_models import (
    ViralReplicationJobRecord,
    ViralReplicationOutboxEventRecord,
)
from app.adapters.providers.fake_viral_providers import (
    FakeAsrTranscriptionProvider,
    FakeVisualUnderstandingProvider,
)
from app.application.viral_replication import ViralReplicationService
from app.application.viral_replication_executor import ViralReplicationExecutor
from app.domain.identity.web_session import WEB_SESSION_COOKIE_NAME
from app.domain.viral_replication.rights import CURRENT_RIGHTS_POLICY_VERSION
from app.ports.viral_replication import TranscriptSegment
from app.settings import settings
from tests.integration.api.test_studio_b3_contracts import _login_web_client
from tests.integration.api.test_viral_replication_e2e import (
    _csrf_headers,
    _FakeSceneDetector,
    _seed_product_with_facts,
    _seed_verified_upload,
    _set_relative_credit_limit,
)
from tests.integration.api.test_web_session_auth import HTTPS_ORIGIN
from tests.integration.conftest import SYNTHETIC_TEST_TENANT_ID

TID = SYNTHETIC_TEST_TENANT_ID
RIGHTS = {"accepted": True, "policy_version": CURRENT_RIGHTS_POLICY_VERSION}


async def _totals(session: AsyncSession, tid: UUID) -> tuple[int, int, int]:
    return await PointsLedgerRepository(session, tenant_id=tid).get_tenant_credit_totals()


async def _outbox_count(session: AsyncSession, job_id: UUID) -> int:
    return int(
        await session.scalar(
            select(func.count())
            .select_from(ViralReplicationOutboxEventRecord)
            .where(ViralReplicationOutboxEventRecord.job_id == job_id)
        )
        or 0
    )


def _executor(session: AsyncSession, tmp_path: Path, sha: str, canary: str = "参考原文") -> ViralReplicationExecutor:
    return ViralReplicationExecutor(
        session,
        tenant_id=TID,
        output_root=tmp_path,
        scene_detector=_FakeSceneDetector(duration=9.0),
        asr_provider=FakeAsrTranscriptionProvider({sha: [TranscriptSegment(0.0, 3.0, canary)]}),
        visual_provider=FakeVisualUnderstandingProvider(),
    )


@pytest.fixture
def _vr_on(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(settings, "viral_replication_enabled", True)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))


@pytest.mark.asyncio
async def test_zz_coord_b7_double_decompose_and_redelivery_charge_once(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, _vr_on: None
) -> None:
    base = await _set_relative_credit_limit(db_session, TID, 1000)
    upload, _ = await _seed_verified_upload(db_session, tenant_id=TID, output_root=tmp_path)
    app, _p, sid, csrf = await _login_web_client(db_session, monkeypatch)
    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as c:
        c.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
        r = await c.post("/api/v1/viral-replications", headers=_csrf_headers(csrf, "p-c1"),
                         json={"reference_upload_id": str(upload.id), "target_duration_seconds": 15,
                               "aspect_ratio": "9:16", "rights_declaration": RIGHTS})
        assert r.status_code == 201, r.text
        jid = UUID(r.json()["job_id"])
        r1 = await c.post(f"/api/v1/viral-replications/{jid}/decompose", headers=_csrf_headers(csrf, "p-d1"))
        r2 = await c.post(f"/api/v1/viral-replications/{jid}/decompose", headers=_csrf_headers(csrf, "p-d2"))
        assert r1.status_code == 202 and r2.status_code == 202, (r1.text, r2.text)
        res, st, rel = await _totals(db_session, TID)
        assert (res - base[0], st - base[1]) == (60, 0)
        assert await _outbox_count(db_session, jid) == 1
        with tenant_scope(TID):
            assert await _executor(db_session, tmp_path, upload.sha256).execute_decompose(jid) == "decomposed"
            assert await _executor(db_session, tmp_path, upload.sha256).execute_decompose(jid) == "decomposed"
        res, st, rel = await _totals(db_session, TID)
        assert (res - base[0], st - base[1], rel - base[2]) == (0, 60, 0)
        r3 = await c.post(f"/api/v1/viral-replications/{jid}/decompose", headers=_csrf_headers(csrf, "p-d3"))
        assert r3.status_code == 409, r3.text
        assert await _totals(db_session, TID) == (res, st, rel)


@pytest.mark.asyncio
async def test_zz_coord_b7_failed_redelivery_never_charges(
    db_session: AsyncSession, tmp_path: Path, _vr_on: None
) -> None:
    base = await _set_relative_credit_limit(db_session, TID, 1000)
    upload, _ = await _seed_verified_upload(db_session, tenant_id=TID, output_root=tmp_path)
    with tenant_scope(TID):
        svc = ViralReplicationService(db_session, tenant_id=TID)
        job = await svc.create_job(reference_upload_id=upload.id, target_duration_seconds=15,
                                   aspect_ratio="9:16", rights_declaration_input=RIGHTS,
                                   idempotency_key="p-fail-job")
        await svc.request_decompose(job_id=job.id)
        upload.status = "purged"
        upload.purged_at = datetime.now(UTC)
        await db_session.flush()
        assert await _executor(db_session, tmp_path, upload.sha256).execute_decompose(job.id) == "failed"
        # Redelivery of the same task after failure.
        outcome: object
        try:
            async with db_session.begin_nested():
                outcome = await _executor(db_session, tmp_path, upload.sha256).execute_decompose(job.id)
        except Exception as exc:  # noqa: BLE001
            outcome = type(exc).__name__
    res, st, rel = await _totals(db_session, TID)
    print("REDELIVERY_OUTCOME", outcome)
    assert (res - base[0], st - base[1]) == (0, 0)
    assert rel - base[2] == 60
    row = await db_session.get(ViralReplicationJobRecord, job.id, populate_existing=True)
    assert row is not None and row.status == "failed"


@pytest.mark.asyncio
async def test_zz_coord_b7_rights_and_insufficient_credits_no_side_effects(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, _vr_on: None
) -> None:
    upload, _ = await _seed_verified_upload(db_session, tenant_id=TID, output_root=tmp_path)
    app, _p, sid, csrf = await _login_web_client(db_session, monkeypatch)
    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as c:
        c.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
        r = await c.post("/api/v1/viral-replications", headers=_csrf_headers(csrf, "p-r1"),
                         json={"reference_upload_id": str(upload.id), "target_duration_seconds": 15,
                               "aspect_ratio": "9:16"})
        assert r.status_code == 201, r.text
        jid = UUID(r.json()["job_id"])
        base = await _set_relative_credit_limit(db_session, TID, 1000)
        for i, decl in enumerate([
            {"accepted": True, "policy_version": "vr-rights-v0"},
            {"accepted": False, "policy_version": CURRENT_RIGHTS_POLICY_VERSION},
        ]):
            rr = await c.post(f"/api/v1/viral-replications/{jid}/decompose",
                              headers=_csrf_headers(csrf, f"p-bad-{i}"), json={"rights_declaration": decl})
            assert rr.status_code == 422, rr.text
        assert await _totals(db_session, TID) == base
        await _set_relative_credit_limit(db_session, TID, 10)
        base2 = await _totals(db_session, TID)
        rr = await c.post(f"/api/v1/viral-replications/{jid}/decompose",
                          headers=_csrf_headers(csrf, "p-poor"), json={"rights_declaration": RIGHTS})
        assert rr.status_code == 409 and rr.json()["code"] == "INSUFFICIENT_CREDITS", rr.text
        assert await _totals(db_session, TID) == base2
        assert await _outbox_count(db_session, jid) == 0
        row = await db_session.get(ViralReplicationJobRecord, jid, populate_existing=True)
        assert row is not None and row.status == "draft" and row.decompose_reservation_id is None


@pytest.mark.asyncio
async def test_zz_coord_b7_flag_off_every_route_no_side_effects(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, _vr_on: None
) -> None:
    base = await _set_relative_credit_limit(db_session, TID, 1000)
    upload, _ = await _seed_verified_upload(db_session, tenant_id=TID, output_root=tmp_path)
    prod_id, _s, fact_id, _pf = await _seed_product_with_facts(db_session, tenant_id=TID)
    with tenant_scope(TID):
        job = await ViralReplicationService(db_session, tenant_id=TID).create_job(
            reference_upload_id=upload.id, target_duration_seconds=15, aspect_ratio="9:16",
            rights_declaration_input=RIGHTS, idempotency_key="p-off-job")
    app, _p, sid, csrf = await _login_web_client(db_session, monkeypatch)
    monkeypatch.setattr(settings, "viral_replication_enabled", False)
    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as c:
        c.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
        calls = [
            ("get", f"/api/v1/viral-replications/{job.id}", None),
            ("post", f"/api/v1/viral-replications/{job.id}/decompose", {"rights_declaration": RIGHTS}),
            ("post", f"/api/v1/viral-replications/{job.id}/contract/freeze",
             {"product_id": str(prod_id), "selected_fact_ids": [str(fact_id)],
              "primary_mechanism": "proof-demonstration", "selected_component": "proof_device"}),
            ("post", f"/api/v1/viral-replications/{job.id}/adapt", None),
            ("post", f"/api/v1/viral-replications/{job.id}/create-project", {}),
        ]
        for i, (m, url, body) in enumerate(calls):
            if m == "get":
                rr = await c.get(url)
            else:
                rr = await c.post(url, headers=_csrf_headers(csrf, f"p-off-{i}"), json=body)
            assert rr.status_code == 422 and rr.json()["code"] == "VIRAL_REPLICATION_NOT_ENABLED", (url, rr.text)
    assert await _totals(db_session, TID) == base
    assert await _outbox_count(db_session, job.id) == 0


@pytest.mark.asyncio
async def test_zz_coord_b7_cross_tenant_http_404_everywhere(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, _vr_on: None
) -> None:
    tid_b = uuid4()
    now = datetime.now(UTC)
    await db_session.execute(
        text("INSERT INTO tenants (id, name, kind, created_at, updated_at) VALUES (:id, 'B', 'personal', :n, :n)"),
        {"id": tid_b, "n": now},
    )
    db_session.info.pop(TENANT_SESSION_INFO_KEY, None)
    with tenant_scope(tid_b):
        await _set_relative_credit_limit(db_session, tid_b, 1000)
        upload_b, _ = await _seed_verified_upload(db_session, tenant_id=tid_b, output_root=tmp_path)
        prod_b, _sb, fact_b, _pb = await _seed_product_with_facts(db_session, tenant_id=tid_b)
        job_b = await ViralReplicationService(db_session, tenant_id=tid_b).create_job(
            reference_upload_id=upload_b.id, target_duration_seconds=15, aspect_ratio="9:16",
            rights_declaration_input=RIGHTS, idempotency_key="p-xt-b")
        base_b = await _totals(db_session, tid_b)
    db_session.info.pop(TENANT_SESSION_INFO_KEY, None)

    base_a = await _set_relative_credit_limit(db_session, TID, 1000)
    upload_a, _ = await _seed_verified_upload(db_session, tenant_id=TID, output_root=tmp_path)
    app, _p, sid, csrf = await _login_web_client(db_session, monkeypatch)
    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as c:
        c.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
        assert (await c.get(f"/api/v1/viral-replications/{job_b.id}")).status_code == 404
        for i, (url, body) in enumerate([
            (f"/api/v1/viral-replications/{job_b.id}/decompose", {"rights_declaration": RIGHTS}),
            (f"/api/v1/viral-replications/{job_b.id}/contract/freeze",
             {"product_id": str(prod_b), "selected_fact_ids": [str(fact_b)],
              "primary_mechanism": "proof-demonstration", "selected_component": "proof_device"}),
            (f"/api/v1/viral-replications/{job_b.id}/adapt", None),
            (f"/api/v1/viral-replications/{job_b.id}/create-project", {}),
            ("/api/v1/viral-replications", {"reference_upload_id": str(upload_b.id),
                                            "target_duration_seconds": 15, "aspect_ratio": "9:16"}),
        ]):
            rr = await c.post(url, headers=_csrf_headers(csrf, f"p-xt-{i}"), json=body)
            assert rr.status_code == 404, (url, rr.status_code, rr.text)
        lst = await c.get("/api/v1/viral-replications?limit=100")
        assert str(job_b.id) not in lst.text
        dl = await c.get(f"/api/v1/uploads/{upload_b.id}/file")
        assert dl.status_code == 404, dl.text
        # Own job, decomposed, then freeze with tenant B's product -> 404, not a leak.
        r = await c.post("/api/v1/viral-replications", headers=_csrf_headers(csrf, "p-xt-own"),
                         json={"reference_upload_id": str(upload_a.id), "target_duration_seconds": 15,
                               "aspect_ratio": "9:16", "rights_declaration": RIGHTS})
        jid = UUID(r.json()["job_id"])
        assert (await c.post(f"/api/v1/viral-replications/{jid}/decompose",
                             headers=_csrf_headers(csrf, "p-xt-dec"))).status_code == 202
        with tenant_scope(TID):
            assert await _executor(db_session, tmp_path, upload_a.sha256).execute_decompose(jid) == "decomposed"
        rr = await c.post(f"/api/v1/viral-replications/{jid}/contract/freeze",
                          headers=_csrf_headers(csrf, "p-xt-frz"),
                          json={"product_id": str(prod_b), "selected_fact_ids": [str(fact_b)],
                                "primary_mechanism": "proof-demonstration", "selected_component": "proof_device"})
        assert rr.status_code == 404, rr.text
    db_session.info.pop(TENANT_SESSION_INFO_KEY, None)
    with tenant_scope(tid_b):
        assert await _totals(db_session, tid_b) == base_b
    db_session.info.pop(TENANT_SESSION_INFO_KEY, None)
    res, st, _rel = await _totals(db_session, TID)
    assert st - base_a[1] == 60 and res - base_a[0] == 0


@pytest.mark.asyncio
async def test_zz_coord_b7_rejected_after_approved_blocks_project_and_no_duplicate(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, _vr_on: None
) -> None:
    await _set_relative_credit_limit(db_session, TID, 1000)
    upload, _ = await _seed_verified_upload(db_session, tenant_id=TID, output_root=tmp_path)
    prod_id, _s, fact_id, _pf = await _seed_product_with_facts(db_session, tenant_id=TID)
    app, _p, sid, csrf = await _login_web_client(db_session, monkeypatch)
    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as c:
        c.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
        r = await c.post("/api/v1/viral-replications", headers=_csrf_headers(csrf, "p-sb-c"),
                         json={"reference_upload_id": str(upload.id), "target_duration_seconds": 15,
                               "aspect_ratio": "9:16", "rights_declaration": RIGHTS})
        jid = UUID(r.json()["job_id"])
        await c.post(f"/api/v1/viral-replications/{jid}/decompose", headers=_csrf_headers(csrf, "p-sb-d"))
        with tenant_scope(TID):
            assert await _executor(db_session, tmp_path, upload.sha256).execute_decompose(jid) == "decomposed"
        rf = await c.post(f"/api/v1/viral-replications/{jid}/contract/freeze", headers=_csrf_headers(csrf, "p-sb-f"),
                          json={"product_id": str(prod_id), "selected_fact_ids": [str(fact_id)],
                                "primary_mechanism": "proof-demonstration", "selected_component": "proof_device"})
        assert rf.status_code == 200, rf.text
        assert (await c.post(f"/api/v1/viral-replications/{jid}/adapt", headers=_csrf_headers(csrf, "p-sb-a"))).status_code == 202
        with tenant_scope(TID):
            assert await ViralReplicationExecutor(db_session, tenant_id=TID, output_root=tmp_path).execute_adapt(jid) == "adapted"
        sb = (await c.get(f"/api/v1/viral-replications/{jid}")).json()["storyboard_version_id"]
        for i, d in enumerate(["approved", "rejected"]):
            ra = await c.post(f"/api/v1/storyboards/{sb}/approval-events", headers=_csrf_headers(csrf, f"p-sb-ev{i}"),
                              json={"decision": d, "reason": "协调人探针"})
            assert ra.status_code in (200, 201), ra.text
        rp = await c.post(f"/api/v1/viral-replications/{jid}/create-project", headers=_csrf_headers(csrf, "p-sb-p0"), json={})
        assert rp.status_code == 409 and rp.json()["code"] == "STORYBOARD_NOT_APPROVED", rp.text
        ra = await c.post(f"/api/v1/storyboards/{sb}/approval-events", headers=_csrf_headers(csrf, "p-sb-ev2"),
                          json={"decision": "approved", "reason": "协调人探针"})
        assert ra.status_code in (200, 201), ra.text
        p1 = await c.post(f"/api/v1/viral-replications/{jid}/create-project", headers=_csrf_headers(csrf, "p-sb-p1"), json={})
        p2 = await c.post(f"/api/v1/viral-replications/{jid}/create-project", headers=_csrf_headers(csrf, "p-sb-p2"), json={})
        assert p1.status_code == 201 and p2.status_code == 201, (p1.text, p2.text)
        pid = p1.json()["video_project_id"]
        assert p2.json()["video_project_id"] == pid
        st = await db_session.scalar(text("SELECT status FROM video_projects WHERE id = :id"), {"id": UUID(pid)})
        assert st == "awaiting_approval", st
        n = await db_session.scalar(
            text("SELECT count(*) FROM video_projects WHERE brief->>'viral_replication_job_id' = :j"), {"j": str(jid)})
        assert n == 1
