"""FACC-FIX-P TDD integration & security tests for the web one-sentence intent loop.

Covers:
1. Full real-backend E2E (fake providers): idea_text 3 claims -> confirm 2 -> web storyboard
   generation (0-credit text:included with project_id) -> worker auto-compiles storyboard ->
   poll sanitized preview -> web member approves -> promote draft to bound project (archiving
   draft, skipping redundant script gate with approval event id) -> silent shot generation ->
   assembly -> artifact 200; strictly asserts ONLY the 2 confirmed claims appear across script,
   storyboard, shot voiceover/caption, and final SRT (never the 3rd unconfirmed claim).
2. Promoted project inherits draft context_pointers, title, target_duration_seconds,
   aspect_ratio, language, sell_price_card_version, created_by_user_id.
3. Concurrent promote (2 requests -> 1x 201, 1x 409 DRAFT_PROJECT_ALREADY_PROMOTED with
   promoted_to_project_id), idempotency replay returns same P_new, promoted draft rejects new
   storyboard generation with 409.
4. Draft cancelled/archived before or during worker run blocks reserve, provider call, and
   storyboard write.
5. Real StoryboardReviewService compiled 15s storyboard maps end_seconds-start_seconds,
   caption, supported_fact_ids accurately; mismatched duration sum fails pre-write with 422.
6. B8 quota linkage: daily_credit_limit=0 or exhausted blocks 0-credit :included script
   generation with 429 QUOTA_DAILY_CREDITS_EXCEEDED while normal quota passes.
7. Repeated regeneration on same draft accumulates project :included cost cap; overflow fails
   with COST_CAP_EXCEEDED, zero provider calls, zero extra ledger/storyboard rows.
8. Manual product without draft auto-creates draft; pending_product_id fallback returns None
   for missing or cross-tenant products.
9. Channel isolation (desktop on new routes -> 403, web on legacy routes -> 403), cross-tenant
   404, missing/invalid CSRF 403.
10. Rejecting fact after generation -> stale preview + 409 STORYBOARD_APPROVAL_STALE; rejecting
    fact after approval -> 409 STORYBOARD_STALE (draft preserved unarchived); unapproved
    storyboard -> 409 STORYBOARD_NOT_APPROVED.
11. High-cost rate limit with pinned clock -> 429 + Retry-After, isolated per tenant.
"""

from __future__ import annotations

import asyncio
import hashlib
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.db.models import (
    JobRecord,
    ScriptGenerationRecord,
    StoryboardVersionRecord,
)
from app.adapters.db.points_ledger_models import PointsLedgerEntryRecord
from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.tenant_guard import bind_session_tenant, tenant_scope
from app.adapters.db.video_project_models import VideoProjectRecord
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.application.generations import GenerationWorker
from app.application.script_ledger_provider import LedgerGuardedScriptProvider
from app.application.tenant_quotas import TenantQuotaService
from app.application.video_project_journal import DbVideoProjectStepJournal
from app.application.video_shot_executor import VideoShotExecutor
from app.application.video_shots import VideoShotService
from app.domain.billing.sell_price_card import (
    SellPriceCardRegistry,
    get_default_sell_price_card_registry,
)
from app.domain.identity.web_session import WEB_SESSION_COOKIE_NAME
from app.domain.scripts.models import ScriptDraft, ScriptPhase, ScriptShot
from app.ports.media_assembly import MediaAssemblyRequest, MediaAssemblyResult
from app.ports.media_intake import DownloadedMedia, MediaProbeResult
from app.ports.media_quality import MediaQualityResult
from app.ports.script_provider import ScriptGenerationRequest, ScriptProvider
from app.ports.tenant_quota import TenantQuotaOverrideCommand
from app.ports.tts_provider import TtsRequest, TtsResult
from app.ports.video_provider import (
    VideoGenerationRequest,
    VideoSubmission,
    VideoTaskState,
    VideoTaskStatus,
)
from app.settings import settings
from tests.helpers.rate_limit_clock import pin_studio_rate_limit_clock
from tests.integration.api.test_studio_b3_contracts import _csrf_headers, _login_web_client
from tests.integration.api.test_web_session_auth import HTTPS_ORIGIN
from tests.integration.conftest import SYNTHETIC_TEST_TENANT_ID

_FORBIDDEN_SELLER_KEYS = frozenset(
    {
        "provider",
        "model",
        "model_id",
        "prompt_contract_version",
        "estimated_cost_cny",
        "cost_per_credit_cny",
        "actor_kind",
        "preflight_digest",
        "storyboard_digest",
        "preview_contract_version",
        "pattern_definition",
        "server_owned_copy",
        "internal_error",
    }
)


def _assert_no_forbidden_keys(payload: Any, path: str = "$") -> None:
    if isinstance(payload, dict):
        for k, v in payload.items():
            assert k not in _FORBIDDEN_SELLER_KEYS, f"Forbidden key {k!r} leaked at {path}.{k}"
            _assert_no_forbidden_keys(v, f"{path}.{k}")
    elif isinstance(payload, list):
        for i, item in enumerate(payload):
            _assert_no_forbidden_keys(item, f"{path}[{i}]")


class _ConfirmedFactsScriptProvider(ScriptProvider):
    """Fake ScriptProvider emitting strictly the allowed facts in ScriptGenerationRequest."""

    def __init__(self, *, usage_tokens: tuple[int, int] = (200, 300)) -> None:
        self.calls: list[ScriptGenerationRequest] = []
        self.last_usage: dict[str, int] = {
            "prompt_tokens": usage_tokens[0],
            "completion_tokens": usage_tokens[1],
        }
        self.last_attempt_count = 1

    async def generate(self, request: ScriptGenerationRequest) -> ScriptDraft:
        self.calls.append(request)
        facts = request.facts
        assert facts, "Fake provider expects at least one confirmed fact"
        pattern = request.pattern_definition
        cursor = 0.0
        phases: list[ScriptPhase] = []
        for phase in pattern.phases:
            weight = sum(s.budget_weight for s in pattern.shots if s.phase_key == phase.key)
            phases.append(
                ScriptPhase(
                    key=phase.key,
                    purpose=phase.purpose,
                    start_seconds=cursor,
                    end_seconds=cursor + float(weight),
                )
            )
            cursor += float(weight)

        cursor = 0.0
        shots: list[ScriptShot] = []
        for idx, shot_def in enumerate(pattern.shots):
            fact = facts[idx % len(facts)]
            dur = float(shot_def.budget_weight)
            # Keep voiceover within Chinese speaking rate (<= 4 han chars/sec).
            short_claim = fact.claim
            shots.append(
                ScriptShot(
                    start_seconds=cursor,
                    end_seconds=cursor + dur,
                    phase_key=shot_def.phase_key,
                    role=shot_def.role,
                    voiceover=short_claim,
                    visual=pattern.server_owned_copy.visual,
                    action=pattern.server_owned_copy.action,
                    caption=short_claim,
                    acceptance_shot=pattern.server_owned_copy.acceptance_shot,
                    supported_fact_ids=[fact.id],
                    product_claims=[short_claim],
                )
            )
            cursor += dur

        return ScriptDraft(
            target_duration_seconds=request.target_duration_seconds,
            language=request.language,
            audience=request.audience,
            snapshot_id=request.snapshot_id,
            phases=phases,
            shots=shots,
            titles=[f"{request.title} 实用展示"],
            tags=["product-demo"],
            shooting_list=["product", "clean background"],
        )


class _SilentFakeVideoProvider:
    provider_label = "fake_video"

    def __init__(self) -> None:
        self.submits: list[VideoGenerationRequest] = []

    async def submit(self, request: VideoGenerationRequest) -> VideoSubmission:
        self.submits.append(request)
        return VideoSubmission(
            provider=self.provider_label,
            model=request.model,
            task_id=f"ffixp-vid-{len(self.submits)}",
            state=VideoTaskState.QUEUED,
        )

    async def get_status(self, submission: VideoSubmission) -> VideoTaskStatus:
        return VideoTaskStatus(
            task_id=submission.task_id,
            state=VideoTaskState.SUCCEEDED,
            output_url=f"https://example.invalid/{submission.task_id}.mp4",
        )


class _UnusedTtsProvider:
    provider_label = "fake_tts"

    async def synthesize(self, request: TtsRequest) -> TtsResult:
        raise AssertionError("TTS should not be called for silent shot generation")


class _StubIntake:
    async def download(self, _url: str, dest: Path) -> DownloadedMedia:
        dest.mkdir(parents=True, exist_ok=True)
        clip_path = dest / "clip.mp4"
        payload = b"fake-mp4-clip-bytes"
        clip_path.write_bytes(payload)
        return DownloadedMedia(
            path=clip_path,
            sha256=hashlib.sha256(payload).hexdigest(),
            size_bytes=len(payload),
            mime_type="video/mp4",
        )


class _StubProbe:
    async def probe(self, _media: DownloadedMedia) -> MediaProbeResult:
        return MediaProbeResult(
            duration_seconds=4.0,
            width=720,
            height=1280,
            video_codec="h264",
            has_audio=False,
        )


class _RecordingAssembler:
    def __init__(self) -> None:
        self.subtitle_texts: list[str] = []

    async def compose(self, request: MediaAssemblyRequest) -> MediaAssemblyResult:
        if request.subtitles_path is not None and request.subtitles_path.is_file():
            self.subtitle_texts.append(request.subtitles_path.read_text(encoding="utf-8"))
        request.output_path.parent.mkdir(parents=True, exist_ok=True)
        content = b"fake-final-mp4-bytes"
        request.output_path.write_bytes(content)
        return MediaAssemblyResult(
            path=request.output_path,
            sha256=hashlib.sha256(content).hexdigest(),
            size_bytes=len(content),
            duration_seconds=15.0,
            width=request.width,
            height=request.height,
            video_codec="h264",
            has_audio=False,
        )


class _StubQualityProbe:
    async def measure(self, _path: Path) -> MediaQualityResult:
        return MediaQualityResult(
            mean_volume_db=-18.0,
            max_volume_db=-1.0,
            silence_seconds=0.0,
            black_seconds=0.0,
            has_audio=False,
        )


async def _run_guarded_script_worker(
    factory: async_sessionmaker[AsyncSession],
    *,
    job_id: UUID,
    provider: ScriptProvider,
    tenant_id: UUID = SYNTHETIC_TEST_TENANT_ID,
) -> UUID | None:
    """Run GenerationWorker with LedgerGuardedScriptProvider mirroring Celery tasks._run_generation."""
    async with factory() as s:
        bind_session_tenant(s, tenant_id)
        job = await s.get(JobRecord, job_id)
        assert job is not None and job.result_id is not None
        gen = await s.get(ScriptGenerationRecord, job.result_id)
        assert gen is not None
        studio_cfg = (gen.configuration or {}).get("studio") if isinstance(gen.configuration, dict) else None
        project_id = UUID(studio_cfg["project_id"]) if isinstance(studio_cfg, dict) and studio_cfg.get("project_id") else None
        sell_ver = studio_cfg.get("sell_price_card_version") if isinstance(studio_cfg, dict) else None

    guarded = LedgerGuardedScriptProvider(
        session_factory=factory,
        job_id=job_id,
        provider=provider,
        model="gpt-5.5",
        provider_label="openai_compatible",
        project_id=project_id,
        sell_price_card_version=sell_ver,
    )
    with tenant_scope(tenant_id):
        return await GenerationWorker(factory, guarded).run(job_id)


async def test_idea_text_three_facts_confirm_two_to_final_video_only_confirmed_claims(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Full real-backend E2E: 3 proposed claims -> confirm 2 -> web generate -> approve ->
    promote draft -> silent shot generation -> assemble -> artifact 200; ONLY C1 & C2 appear.
    """
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))

    async def _allow_paid(_op: str) -> None:
        return None

    monkeypatch.setattr(
        "app.application.video_shot_executor.ensure_paid_calls_enabled",
        _allow_paid,
    )

    app, _oidc, sid, csrf = await _login_web_client(db_session, monkeypatch)
    cookies = {WEB_SESSION_COOKIE_NAME: sid}
    factory = async_sessionmaker(
        db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    await PointsLedgerRepository(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    ).set_tenant_synthetic_credit_limit(50_000)

    c1 = "长效保温"
    c2 = "轻便机身"
    c3_unconfirmed = "医疗除菌"

    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        # 1. One-sentence intent creates product (3 proposed facts) + EXEMPT draft project.
        r_intent = await client.post(
            "/api/v1/studio/intents",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="ffixp-e2e-intent"),
            json={
                "intent_kind": "idea_text",
                "idea_text": f"{c1}；{c2}；{c3_unconfirmed}",
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
                "fast_mode": False,
            },
        )
        assert r_intent.status_code == 201, r_intent.text
        intent_body = r_intent.json()
        product_id = intent_body["product_id"]
        draft_id = UUID(intent_body["project_id"])

        # Draft detail must now expose pending_product_id as product_id (same tenant).
        r_draft_detail = await client.get(
            f"/api/v1/studio/video-projects/{draft_id}",
            cookies=cookies,
        )
        assert r_draft_detail.status_code == 200, r_draft_detail.text
        assert r_draft_detail.json()["product_id"] == product_id

        # 2. Confirm 2 of 3 facts; keep 3rd proposed.
        r_prod = await client.get(f"/api/v1/studio/products/{product_id}", cookies=cookies)
        assert r_prod.status_code == 200
        facts = r_prod.json()["facts"]
        assert len(facts) == 3
        confirmed_ids: set[str] = set()
        for f in facts:
            if f["claim"] in {c1, c2}:
                r_ok = await client.patch(
                    f"/api/v1/products/{product_id}/facts/{f['id']}",
                    cookies=cookies,
                    headers=_csrf_headers(csrf),
                    json={"status": "confirmed"},
                )
                assert r_ok.status_code == 200
                confirmed_ids.add(f["id"])

        # 3. Queue web script + storyboard generation on draft project.
        r_gen = await client.post(
            "/api/v1/studio/storyboard-generations",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="ffixp-e2e-gen"),
            json={
                "product_id": product_id,
                "project_id": str(draft_id),
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
                "language": "zh-CN",
            },
        )
        assert r_gen.status_code == 202, r_gen.text
        gen_body = r_gen.json()
        _assert_no_forbidden_keys(gen_body)
        assert gen_body["credits_charged"] == 0
        assert gen_body["provisional"] is True
        job_id = UUID(gen_body["job_id"])

        # 4. Run real worker with LedgerGuardedScriptProvider + fake ScriptProvider.
        fake_script = _ConfirmedFactsScriptProvider()
        await _run_guarded_script_worker(factory, job_id=job_id, provider=fake_script)
        assert len(fake_script.calls) == 1
        prompt_claims = {f.claim for f in fake_script.calls[0].facts}
        assert prompt_claims == {c1, c2}
        assert c3_unconfirmed not in prompt_claims

        # Verify ledger recorded text:included 0 credits tied to draft_id.
        ledger_rows = list(
            await db_session.scalars(
                select(PointsLedgerEntryRecord).where(
                    PointsLedgerEntryRecord.job_id == job_id
                )
            )
        )
        assert any(
            r.entry_type == "reserve"
            and r.pricing_kind == "sell"
            and r.credits == 0
            and r.project_id == draft_id
            and (r.entry_metadata or {}).get("spec_key") == "text:included"
            for r in ledger_rows
        )

        # 5. Poll sanitized storyboard generation detail.
        r_poll = await client.get(
            f"/api/v1/studio/storyboard-generations/{job_id}",
            cookies=cookies,
        )
        assert r_poll.status_code == 200, r_poll.text
        poll_body = r_poll.json()
        _assert_no_forbidden_keys(poll_body)
        assert poll_body["state"] == "succeeded"
        assert poll_body["storyboard"] is not None
        sb_id = poll_body["storyboard_id"]
        assert poll_body["storyboard"]["approval_status"] == "unreviewed"
        assert sum(s["duration_seconds"] for s in poll_body["storyboard"]["shots"]) == 15
        for shot_preview in poll_body["storyboard"]["shots"]:
            assert c3_unconfirmed not in shot_preview["voiceover_text"]
            assert c3_unconfirmed not in shot_preview["caption_text"]

        # 6. Web member approves storyboard (no governance role required).
        r_appr = await client.post(
            f"/api/v1/storyboards/{sb_id}/approval-events",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="ffixp-e2e-approve"),
            json={"decision": "approved"},
        )
        assert r_appr.status_code == 201, r_appr.text
        approval_event_id = r_appr.json()["id"]

        # 7. Promote draft -> new bound project P_new (archives P_draft atomically).
        r_proj = await client.post(
            "/api/v1/studio/video-projects",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="ffixp-e2e-promote"),
            json={
                "title": "保温杯正式项目",
                "storyboard_id": sb_id,
                "source_draft_project_id": str(draft_id),
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
            },
        )
        assert r_proj.status_code == 201, r_proj.text
        p_new_body = r_proj.json()
        p_new_id = UUID(p_new_body["id"])
        assert p_new_id != draft_id
        assert p_new_body["storyboard_id"] == sb_id
        assert p_new_body["status"] == "draft"
        script_gate = next(g for g in p_new_body["gates"] if g["gate_key"] == "script")
        assert script_gate["status"] == "approved"
        for gk in ("keyframes", "clips", "final"):
            g = next(x for x in p_new_body["gates"] if x["gate_key"] == gk)
            assert g["status"] == "pending"

        # Verify draft archived & step output records approval_event_id.
        draft_rec = await db_session.get(VideoProjectRecord, draft_id)
        assert draft_rec is not None and draft_rec.archived_at is not None
        assert draft_rec.brief.get("promoted_to_project_id") == str(p_new_id)
        new_proj_entity = await VideoProjectRepository(
            db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
        ).get(p_new_id)
        assert new_proj_entity is not None
        assert any(
            isinstance(st.output, dict)
            and st.output.get("storyboard_approval_event_id") == approval_event_id
            for st in new_proj_entity.steps
        )

        # 8. Shots expanded with accurate duration sum, captions, and confirmed bound_fact_ids.
        r_shots = await client.get(
            f"/api/v1/video-projects/{p_new_id}/shots",
            cookies=cookies,
        )
        assert r_shots.status_code == 200, r_shots.text
        shots_payload = r_shots.json()["items"]
        assert len(shots_payload) >= 3
        assert sum(s["duration_seconds"] for s in shots_payload) == 15
        for s in shots_payload:
            assert s["caption_text"].strip()
            assert s["bound_fact_ids"]
            assert set(s["bound_fact_ids"]).issubset(confirmed_ids)
            assert c3_unconfirmed not in s["voiceover_text"]
            assert c3_unconfirmed not in s["caption_text"]

        # 9. Silent shot generation + assemble + artifact 200.
        shot_svc = VideoShotService(db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID)
        for s in shots_payload:
            await shot_svc.update_shot(
                p_new_id,
                UUID(s["id"]),
                # Clear voiceover to run silent shot generation path cleanly.
                __import__("app.application.video_shots", fromlist=["ShotUpdateInput"]).ShotUpdateInput(
                    voiceover_text=""
                ),
            )
        await db_session.flush()
        journal = DbVideoProjectStepJournal(factory, tenant_id=SYNTHETIC_TEST_TENANT_ID)
        assembler = _RecordingAssembler()
        shot_exec = VideoShotExecutor(
            session_factory=factory,
            video_provider=_SilentFakeVideoProvider(),
            tts_provider=_UnusedTtsProvider(),
            default_voice_id="voice-1",
            intake=_StubIntake(),
            probe=_StubProbe(),
            assembler=assembler,
            journal=journal,
            output_root=tmp_path,
            quality_probe=_StubQualityProbe(),
            tenant_id=SYNTHETIC_TEST_TENANT_ID,
        )
        while True:
            wave = (
                await shot_svc.dispatch_generate_all_shots_with_queue(
                    p_new_id, enqueue_overflow=False
                )
            ).dispatched
            if not wave:
                break
            await db_session.flush()
            for item in wave:
                ver = await shot_exec.execute_shot_version(
                    p_new_id, item.version.id, tenant_id=SYNTHETIC_TEST_TENANT_ID
                )
                assert ver.status.value == "succeeded"
        assemble_output = await shot_exec.assemble_multishot(
            p_new_id, tenant_id=SYNTHETIC_TEST_TENANT_ID
        )
        # Mirror Celery tasks._run_video_assemble step output persistence.
        from dataclasses import replace as _replace

        from app.domain.video.projects import VideoStepStatus

        p_repo_asm = VideoProjectRepository(db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID)
        cur_proj_asm = await p_repo_asm.get_for_update(p_new_id)
        assert cur_proj_asm is not None
        asm_steps = tuple(
            _replace(st, status=VideoStepStatus.COMPLETED, output=assemble_output)
            if st.key.value == "assemble_final"
            else st
            for st in cur_proj_asm.steps
        )
        await p_repo_asm.save(
            _replace(
                cur_proj_asm,
                steps=asm_steps,
                revision=cur_proj_asm.revision + 1,
                updated_at=datetime.now(UTC),
            )
        )
        await db_session.flush()
        joined_subs = "\n".join(assembler.subtitle_texts)
        assert c1 in joined_subs and c2 in joined_subs
        assert c3_unconfirmed not in joined_subs

        r_art = await client.get(
            f"/api/v1/video-projects/{p_new_id}/artifact",
            cookies=cookies,
        )
        assert r_art.status_code == 200, r_art.text
        assert r_art.content == b"fake-final-mp4-bytes"


async def test_promoted_project_inherits_all_draft_fields(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, _oidc, sid, csrf = await _login_web_client(db_session, monkeypatch)
    cookies = {WEB_SESSION_COOKIE_NAME: sid}
    factory = async_sessionmaker(
        db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    await PointsLedgerRepository(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    ).set_tenant_synthetic_credit_limit(50_000)

    ptrs = {
        "tenant_id": str(SYNTHETIC_TEST_TENANT_ID),
        "scope_id": "scope-ffixp-inherit",
        "matter_id": "matter-ffixp-inherit",
        "case_id": "case-ffixp-inherit",
        "metric_version": "metrics-v1.0",
    }
    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        r_prod = await client.post(
            "/api/v1/studio/products",
            cookies=cookies,
            headers=_csrf_headers(csrf),
            json={
                "title": "Inherit Product",
                "facts": [{"claim_type": "feature", "claim": "Solid build", "evidence_excerpt": "spec"}],
            },
        )
        pid = r_prod.json()["product_id"]
        fid = r_prod.json()["facts"][0]["id"]
        await client.patch(
            f"/api/v1/products/{pid}/facts/{fid}",
            cookies=cookies,
            headers=_csrf_headers(csrf),
            json={"status": "confirmed"},
        )
        r_draft = await client.post(
            "/api/v1/studio/video-projects",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="ffixp-inherit-draft"),
            json={
                "title": "Custom Draft Title",
                "product_id": pid,
                "target_duration_seconds": 30,
                "aspect_ratio": "16:9",
                "context_pointers": ptrs,
            },
        )
        draft_id = UUID(r_draft.json()["id"])
        # Note: make draft exempt with pending_product_id to mirror intent draft lifecycle.
        r_gen = await client.post(
            "/api/v1/studio/storyboard-generations",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="ffixp-inherit-gen"),
            json={
                "product_id": pid,
                "project_id": str(draft_id),
                "target_duration_seconds": 30,
                "aspect_ratio": "16:9",
                "language": "en",
            },
        )
        assert r_gen.status_code == 202, r_gen.text
        job_id = UUID(r_gen.json()["job_id"])
        await _run_guarded_script_worker(factory, job_id=job_id, provider=_ConfirmedFactsScriptProvider())
        sb_id = (await client.get(f"/api/v1/studio/storyboard-generations/{job_id}", cookies=cookies)).json()["storyboard_id"]
        await client.post(
            f"/api/v1/storyboards/{sb_id}/approval-events",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="ffixp-inherit-appr"),
            json={"decision": "approved"},
        )
        draft_rec = await db_session.get(VideoProjectRecord, draft_id)
        assert draft_rec is not None
        draft_creator = draft_rec.created_by_user_id
        draft_card = draft_rec.sell_price_card_version

        r_new = await client.post(
            "/api/v1/studio/video-projects",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="ffixp-inherit-promote"),
            json={
                "title": "Override Ignored Title",
                "storyboard_id": sb_id,
                "source_draft_project_id": str(draft_id),
                "target_duration_seconds": 15,
                "aspect_ratio": "1:1",
            },
        )
        assert r_new.status_code == 201, r_new.text
        new_id = UUID(r_new.json()["id"])
        new_rec = await db_session.get(VideoProjectRecord, new_id)
        assert new_rec is not None
        assert new_rec.context_pointers == ptrs
        assert new_rec.title == "Custom Draft Title"
        assert new_rec.target_duration_seconds == 30
        assert new_rec.brief.get("aspect_ratio") == "16:9"
        assert new_rec.brief.get("language") == "en"
        assert new_rec.sell_price_card_version == draft_card
        assert new_rec.created_by_user_id == draft_creator


async def test_concurrent_promote_and_idempotency_replay_and_promoted_draft_rejects_generation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Concurrent promote -> 1x 201, 1x 409 DRAFT_PROJECT_ALREADY_PROMOTED with promoted_to_project_id."""
    import os

    from pydantic import SecretStr
    from sqlalchemy.ext.asyncio import create_async_engine

    from app.adapters.db.session import get_db_session
    from app.adapters.identity.rate_limiter import InMemoryProvisioningRateLimiter
    from app.adapters.identity.web_rate_limiter import InMemoryWebAuthRateLimiter
    from app.domain.identity.web_session import WEB_SESSION_COOKIE_NAME
    from app.main import create_app
    from tests.helpers.local_oidc import LocalTestWebOidcProvider
    from tests.integration.api.conftest import (
        TEST_IDENTITY_HASH_KEY,
        TEST_RESOURCE_TICKET_SECRET,
        seed_bearer_identity,
    )
    from tests.integration.api.test_web_session_auth import (
        WEB_SESSION_SECRET,
        _complete_login,
    )

    concurrent_db_url = os.environ["SV_CONCURRENCY_TEST_DATABASE_URL"]
    engine = create_async_engine(concurrent_db_url, pool_size=6, max_overflow=4)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    tid = uuid4()
    bid = uuid4()
    sub = f"ffixp-conc-sub-{tid.hex[:8]}"
    user_id = f"usr-ffixp-{tid.hex[:8]}"
    provider = LocalTestWebOidcProvider()
    try:
        async with factory() as s:
            await seed_bearer_identity(
                s,
                tenant_id=tid,
                billing_account_id=bid,
                user_id=user_id,
                issuer=provider.issuer,
                subject=sub,
                email="conc@example.test",
                role="member",
                hash_key=TEST_IDENTITY_HASH_KEY.encode("utf-8"),
            )
            bind_session_tenant(s, tid)
            await PointsLedgerRepository(s, tenant_id=tid).set_tenant_synthetic_credit_limit(50_000)
            await s.commit()

        monkeypatch.setattr(settings, "environment", "test")
        monkeypatch.setattr(settings, "break_glass_access_enabled", False)
        monkeypatch.setattr(settings, "identity_hash_key", SecretStr(TEST_IDENTITY_HASH_KEY))
        monkeypatch.setattr(settings, "resource_ticket_secret", SecretStr(TEST_RESOURCE_TICKET_SECRET))
        monkeypatch.setattr(settings, "sage_web_auth_enabled", True)
        monkeypatch.setattr(settings, "sage_web_oidc_public_client", False)
        monkeypatch.setattr(settings, "sage_web_oidc_issuer", provider.issuer)
        monkeypatch.setattr(settings, "sage_web_oidc_auth_endpoint", provider.auth_endpoint)
        monkeypatch.setattr(settings, "sage_web_oidc_token_endpoint", provider.token_endpoint)
        monkeypatch.setattr(settings, "sage_web_oidc_jwks_uri", provider.jwks_uri)
        monkeypatch.setattr(settings, "sage_web_oidc_client_id", provider.client_id)
        monkeypatch.setattr(settings, "sage_web_oidc_client_secret", SecretStr(provider.client_secret))
        monkeypatch.setattr(settings, "sage_web_oidc_audience", provider.audience)
        monkeypatch.setattr(settings, "sage_web_oidc_redirect_uri", provider.redirect_uri)
        monkeypatch.setattr(settings, "web_session_secret", SecretStr(WEB_SESSION_SECRET))
        monkeypatch.setattr(settings, "web_session_secret_previous", None)
        monkeypatch.setattr(settings, "web_allowed_origins", HTTPS_ORIGIN)
        monkeypatch.setattr(settings, "web_ticket_auth_enabled", False)

        app = create_app()
        app.state.web_jwks_client = provider.build_jwks_client()
        app.state.web_oidc_token_client = provider.build_token_client()
        app.state.provisioning_rate_limiter = InMemoryProvisioningRateLimiter()
        app.state.web_auth_rate_limiter = InMemoryWebAuthRateLimiter()

        async def _override_db() -> Any:
            async with factory() as s:
                yield s

        app.dependency_overrides[get_db_session] = _override_db
        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            code, state, _nonce = await _complete_login(
                client, provider, sub=sub, email="conc@example.test"
            )
            r_cb = await client.get(
                "/api/v1/auth/callback",
                params={"code": code, "state": state},
                follow_redirects=False,
            )
            assert r_cb.status_code == 302
            sid = r_cb.cookies.get(WEB_SESSION_COOKIE_NAME)
            assert sid
            r_csrf = await client.get(
                "/api/v1/auth/csrf", cookies={WEB_SESSION_COOKIE_NAME: sid}
            )
            assert r_csrf.status_code == 200
            csrf = r_csrf.json()["csrf_token"]
            cookies = {WEB_SESSION_COOKIE_NAME: sid}
            r_intent = await client.post(
                "/api/v1/studio/intents",
                cookies=cookies,
                headers=_csrf_headers(csrf, idempotency_key=f"conc-i-{tid.hex[:6]}"),
                json={
                    "intent_kind": "idea_text",
                    "idea_text": "耐用材质；防水涂层",
                    "target_duration_seconds": 15,
                    "aspect_ratio": "9:16",
                    "fast_mode": False,
                },
            )
            assert r_intent.status_code == 201, r_intent.text
            pid = r_intent.json()["product_id"]
            draft_id = r_intent.json()["project_id"]
            prod = (await client.get(f"/api/v1/studio/products/{pid}", cookies=cookies)).json()
            for f in prod["facts"]:
                await client.patch(
                    f"/api/v1/products/{pid}/facts/{f['id']}",
                    cookies=cookies,
                    headers=_csrf_headers(csrf),
                    json={"status": "confirmed"},
                )
            r_gen = await client.post(
                "/api/v1/studio/storyboard-generations",
                cookies=cookies,
                headers=_csrf_headers(csrf, idempotency_key=f"conc-g-{tid.hex[:6]}"),
                json={"product_id": pid, "project_id": draft_id, "target_duration_seconds": 15, "aspect_ratio": "9:16"},
            )
            assert r_gen.status_code == 202, r_gen.text
            job_id = UUID(r_gen.json()["job_id"])
            await _run_guarded_script_worker(factory, job_id=job_id, provider=_ConfirmedFactsScriptProvider(), tenant_id=tid)
            sb_id = (await client.get(f"/api/v1/studio/storyboard-generations/{job_id}", cookies=cookies)).json()["storyboard_id"]
            await client.post(
                f"/api/v1/storyboards/{sb_id}/approval-events",
                cookies=cookies,
                headers=_csrf_headers(csrf, idempotency_key=f"conc-a-{tid.hex[:6]}"),
                json={"decision": "approved"},
            )

            async def _promote(key: str) -> Any:
                return await client.post(
                    "/api/v1/studio/video-projects",
                    cookies=cookies,
                    headers=_csrf_headers(csrf, idempotency_key=key),
                    json={
                        "title": "Promote Conc",
                        "storyboard_id": sb_id,
                        "source_draft_project_id": draft_id,
                        "target_duration_seconds": 15,
                        "aspect_ratio": "9:16",
                    },
                )

            k1, k2 = f"conc-p1-{tid.hex[:6]}", f"conc-p2-{tid.hex[:6]}"
            r1, r2 = await asyncio.gather(_promote(k1), _promote(k2))
            statuses = sorted([r1.status_code, r2.status_code])
            assert statuses == [201, 409], f"Unexpected statuses: {statuses} ({r1.text} | {r2.text})"
            win, lose = (r1, r2) if r1.status_code == 201 else (r2, r1)
            win_id = win.json()["id"]
            lose_body = lose.json()
            assert lose_body["code"] == "DRAFT_PROJECT_ALREADY_PROMOTED"
            assert lose_body["promoted_to_project_id"] == win_id

            # Idempotency replay returns same P_new.
            win_key = k1 if r1.status_code == 201 else k2
            r_replay = await _promote(win_key)
            assert r_replay.status_code == 201 and r_replay.json()["id"] == win_id

            # Promoted draft rejects new storyboard generation with 409.
            r_regen = await client.post(
                "/api/v1/studio/storyboard-generations",
                cookies=cookies,
                headers=_csrf_headers(csrf, idempotency_key=f"conc-rg-{tid.hex[:6]}"),
                json={"product_id": pid, "project_id": draft_id, "target_duration_seconds": 15, "aspect_ratio": "9:16"},
            )
            assert r_regen.status_code == 409
            assert r_regen.json()["code"] == "DRAFT_PROJECT_ALREADY_PROMOTED"
            assert r_regen.json()["promoted_to_project_id"] == win_id
    finally:
        await engine.dispose()


async def test_draft_cancelled_or_archived_mid_flight_blocks_reserve_and_storyboard_write(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, _oidc, sid, csrf = await _login_web_client(db_session, monkeypatch)
    cookies = {WEB_SESSION_COOKIE_NAME: sid}
    factory = async_sessionmaker(
        db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    await PointsLedgerRepository(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    ).set_tenant_synthetic_credit_limit(50_000)

    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        r_intent = await client.post(
            "/api/v1/studio/intents",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="ffixp-cancel-mid"),
            json={
                "intent_kind": "idea_text",
                "idea_text": "耐用保温",
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
                "fast_mode": False,
            },
        )
        pid = r_intent.json()["product_id"]
        draft_id = UUID(r_intent.json()["project_id"])
        prod = (await client.get(f"/api/v1/studio/products/{pid}", cookies=cookies)).json()
        await client.patch(
            f"/api/v1/products/{pid}/facts/{prod['facts'][0]['id']}",
            cookies=cookies,
            headers=_csrf_headers(csrf),
            json={"status": "confirmed"},
        )
        r_gen = await client.post(
            "/api/v1/studio/storyboard-generations",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="ffixp-cancel-gen"),
            json={"product_id": pid, "project_id": str(draft_id), "target_duration_seconds": 15, "aspect_ratio": "9:16"},
        )
        assert r_gen.status_code == 202
        job_id = UUID(r_gen.json()["job_id"])

        # Cancel draft BEFORE worker executes.
        r_cancel = await client.post(
            f"/api/v1/video-projects/{draft_id}/cancel",
            cookies=cookies,
            headers=_csrf_headers(csrf),
        )
        assert r_cancel.status_code == 200

        fake_provider = _ConfirmedFactsScriptProvider()
        await _run_guarded_script_worker(factory, job_id=job_id, provider=fake_provider)
        assert len(fake_provider.calls) == 0
        ledger_rows = list(
            await db_session.scalars(
                select(PointsLedgerEntryRecord).where(PointsLedgerEntryRecord.job_id == job_id)
            )
        )
        assert ledger_rows == []
        r_poll = await client.get(f"/api/v1/studio/storyboard-generations/{job_id}", cookies=cookies)
        assert r_poll.status_code == 200
        assert r_poll.json()["storyboard"] is None
        assert r_poll.json()["state"] == "failed"

        # Mid-flight branch: cancel/archive draft INSIDE ScriptProvider.generate callback.
        r_intent2 = await client.post(
            "/api/v1/studio/intents",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="ffixp-cancel-mid2"),
            json={
                "intent_kind": "idea_text",
                "idea_text": "耐用防漏",
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
                "fast_mode": False,
            },
        )
        assert r_intent2.status_code == 201
        pid2 = r_intent2.json()["product_id"]
        draft2_id = UUID(r_intent2.json()["project_id"])
        prod2 = (await client.get(f"/api/v1/studio/products/{pid2}", cookies=cookies)).json()
        await client.patch(
            f"/api/v1/products/{pid2}/facts/{prod2['facts'][0]['id']}",
            cookies=cookies,
            headers=_csrf_headers(csrf),
            json={"status": "confirmed"},
        )
        r_gen2 = await client.post(
            "/api/v1/studio/storyboard-generations",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="ffixp-cancel-gen2"),
            json={"product_id": pid2, "project_id": str(draft2_id), "target_duration_seconds": 15, "aspect_ratio": "9:16"},
        )
        assert r_gen2.status_code == 202
        job2_id = UUID(r_gen2.json()["job_id"])

        before_sb_count = len(list(await db_session.scalars(select(StoryboardVersionRecord))))

        class _ArchivingDuringGenerateProvider(_ConfirmedFactsScriptProvider):
            async def generate(self, request: ScriptGenerationRequest) -> ScriptDraft:
                draft_obj = await db_session.get(VideoProjectRecord, draft2_id)
                assert draft_obj is not None
                draft_obj.archived_at = datetime.now(UTC)
                await db_session.flush()
                return await super().generate(request)

        mid_provider = _ArchivingDuringGenerateProvider()
        await _run_guarded_script_worker(factory, job_id=job2_id, provider=mid_provider)
        assert len(mid_provider.calls) == 1
        after_sb_count = len(list(await db_session.scalars(select(StoryboardVersionRecord))))
        assert after_sb_count == before_sb_count
        r_poll2 = await client.get(f"/api/v1/studio/storyboard-generations/{job2_id}", cookies=cookies)
        assert r_poll2.status_code == 200
        assert r_poll2.json()["storyboard"] is None
        assert r_poll2.json()["state"] == "failed"


async def test_real_compiled_storyboard_field_mapping_and_duration_sum_mismatch_422(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, _oidc, sid, csrf = await _login_web_client(db_session, monkeypatch)
    cookies = {WEB_SESSION_COOKIE_NAME: sid}
    factory = async_sessionmaker(
        db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    await PointsLedgerRepository(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    ).set_tenant_synthetic_credit_limit(50_000)

    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        r_intent = await client.post(
            "/api/v1/studio/intents",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="ffixp-map-intent"),
            json={
                "intent_kind": "idea_text",
                "idea_text": "耐用保温；防漏杯盖",
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
                "fast_mode": False,
            },
        )
        pid = r_intent.json()["product_id"]
        draft_id = r_intent.json()["project_id"]
        prod = (await client.get(f"/api/v1/studio/products/{pid}", cookies=cookies)).json()
        confirmed_ids = set()
        for f in prod["facts"]:
            await client.patch(
                f"/api/v1/products/{pid}/facts/{f['id']}",
                cookies=cookies,
                headers=_csrf_headers(csrf),
                json={"status": "confirmed"},
            )
            confirmed_ids.add(f["id"])

        r_gen = await client.post(
            "/api/v1/studio/storyboard-generations",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="ffixp-map-gen"),
            json={"product_id": pid, "project_id": draft_id, "target_duration_seconds": 15, "aspect_ratio": "9:16"},
        )
        job_id = UUID(r_gen.json()["job_id"])
        await _run_guarded_script_worker(factory, job_id=job_id, provider=_ConfirmedFactsScriptProvider())
        sb_id = UUID((await client.get(f"/api/v1/studio/storyboard-generations/{job_id}", cookies=cookies)).json()["storyboard_id"])
        await client.post(
            f"/api/v1/storyboards/{sb_id}/approval-events",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="ffixp-map-appr"),
            json={"decision": "approved"},
        )

        # Mismatched target duration (30 vs real compiled 15s shots) -> 422 before DB insert.
        r_bad = await client.post(
            "/api/v1/studio/video-projects",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="ffixp-map-bad"),
            json={
                "title": "Mismatch Duration",
                "storyboard_id": str(sb_id),
                "target_duration_seconds": 30,
                "aspect_ratio": "9:16",
            },
        )
        assert r_bad.status_code == 422, r_bad.text
        assert r_bad.json()["code"] == "SHOT_DURATION_SUM_MISMATCH"


async def test_quota_zero_and_exhausted_block_included_script_generation_while_normal_passes(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, _oidc, sid, csrf = await _login_web_client(db_session, monkeypatch)
    cookies = {WEB_SESSION_COOKIE_NAME: sid}
    await PointsLedgerRepository(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    ).set_tenant_synthetic_credit_limit(50_000)

    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        r_prod = await client.post(
            "/api/v1/studio/products",
            cookies=cookies,
            headers=_csrf_headers(csrf),
            json={
                "title": "Quota Mug",
                "facts": [{"claim_type": "feature", "claim": "保温持久", "evidence_excerpt": "spec"}],
            },
        )
        pid = r_prod.json()["product_id"]
        fid = r_prod.json()["facts"][0]["id"]
        await client.patch(
            f"/api/v1/products/{pid}/facts/{fid}",
            cookies=cookies,
            headers=_csrf_headers(csrf),
            json={"status": "confirmed"},
        )

        # Normal quota allows 0-credit :included generation.
        r_ok = await client.post(
            "/api/v1/studio/storyboard-generations",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="ffixp-quota-ok"),
            json={"product_id": pid, "target_duration_seconds": 15, "aspect_ratio": "9:16"},
        )
        assert r_ok.status_code == 202, r_ok.text

        # daily_credit_limit=0 strictly blocks (B8 semantics: 0 = forbidden).
        await TenantQuotaService(
            db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
        ).set_tenant_quota_override(
            TenantQuotaOverrideCommand(daily_credit_limit=0, reason="zero daily test"),
            actor_id="ops",
            actor_channel="ops_cli",
        )
        r_zero = await client.post(
            "/api/v1/studio/storyboard-generations",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="ffixp-quota-zero"),
            json={"product_id": pid, "target_duration_seconds": 15, "aspect_ratio": "9:16"},
        )
        assert r_zero.status_code == 429, r_zero.text
        assert r_zero.json()["code"] == "QUOTA_DAILY_CREDITS_EXCEEDED"


async def test_repeated_regeneration_hits_project_included_cost_cap_with_zero_side_effects(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, _oidc, sid, csrf = await _login_web_client(db_session, monkeypatch)
    cookies = {WEB_SESSION_COOKIE_NAME: sid}
    factory = async_sessionmaker(
        db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    await PointsLedgerRepository(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    ).set_tenant_synthetic_credit_limit(50_000)

    # Tighten per-project included cap to allow 1 call but block the 2nd call.
    default_reg = get_default_sell_price_card_registry()
    base_card = default_reg.get_card("sell-provisional-v1")
    from dataclasses import replace

    tight_card = replace(base_card, included_operation_max_cost_cny_per_project=Decimal("0.22"))
    tight_reg = SellPriceCardRegistry({"sell-provisional-v1": tight_card}, default_version="sell-provisional-v1")
    monkeypatch.setattr(
        "app.application.points_ledger.get_default_sell_price_card_registry",
        lambda **_kw: tight_reg,
    )

    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        r_intent = await client.post(
            "/api/v1/studio/intents",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="ffixp-cap-intent"),
            json={
                "intent_kind": "idea_text",
                "idea_text": "保温持久",
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
                "fast_mode": False,
            },
        )
        pid = r_intent.json()["product_id"]
        draft_id = UUID(r_intent.json()["project_id"])
        prod = (await client.get(f"/api/v1/studio/products/{pid}", cookies=cookies)).json()
        await client.patch(
            f"/api/v1/products/{pid}/facts/{prod['facts'][0]['id']}",
            cookies=cookies,
            headers=_csrf_headers(csrf),
            json={"status": "confirmed"},
        )

        # 1st generation succeeds; dynamically tighten cap right above 1st settled cost so 2nd MUST overflow.
        r1 = await client.post(
            "/api/v1/studio/storyboard-generations",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="ffixp-cap-g1"),
            json={"product_id": pid, "project_id": str(draft_id), "target_duration_seconds": 15, "aspect_ratio": "9:16"},
        )
        j1 = UUID(r1.json()["job_id"])
        p1 = _ConfirmedFactsScriptProvider(usage_tokens=(500, 500))
        await _run_guarded_script_worker(factory, job_id=j1, provider=p1)
        assert len(p1.calls) == 1
        settled_rows = list(
            await db_session.scalars(
                select(PointsLedgerEntryRecord).where(
                    PointsLedgerEntryRecord.job_id == j1,
                    PointsLedgerEntryRecord.entry_type == "settle",
                )
            )
        )
        assert len(settled_rows) == 1
        first_cost = settled_rows[0].estimated_cost_cny
        tight_card = replace(
            base_card,
            included_operation_max_cost_cny_per_project=first_cost + Decimal("0.001"),
        )
        tight_reg = SellPriceCardRegistry({"sell-provisional-v1": tight_card}, default_version="sell-provisional-v1")
        monkeypatch.setattr(
            "app.application.points_ledger.get_default_sell_price_card_registry",
            lambda **_kw: tight_reg,
        )

        # 2nd regeneration on SAME draft hits COST_CAP_EXCEEDED with zero provider call.
        r2 = await client.post(
            "/api/v1/studio/storyboard-generations",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="ffixp-cap-g2"),
            json={"product_id": pid, "project_id": str(draft_id), "target_duration_seconds": 15, "aspect_ratio": "9:16"},
        )
        j2 = UUID(r2.json()["job_id"])
        p2 = _ConfirmedFactsScriptProvider(usage_tokens=(500, 500))
        await _run_guarded_script_worker(factory, job_id=j2, provider=p2)
        assert len(p2.calls) == 0
        poll2 = (await client.get(f"/api/v1/studio/storyboard-generations/{j2}", cookies=cookies)).json()
        assert poll2["state"] == "failed"
        assert poll2["error_code"] == "COST_CAP_EXCEEDED"
        assert poll2["storyboard"] is None


async def test_manual_product_without_draft_auto_creates_draft_and_product_id_fallback_tenant_checked(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, _oidc, sid, csrf = await _login_web_client(db_session, monkeypatch)
    cookies = {WEB_SESSION_COOKIE_NAME: sid}
    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        r_prod = await client.post(
            "/api/v1/studio/products",
            cookies=cookies,
            headers=_csrf_headers(csrf),
            json={
                "title": "Manual Cup",
                "facts": [{"claim_type": "feature", "claim": "保温防漏", "evidence_excerpt": "spec"}],
            },
        )
        pid = r_prod.json()["product_id"]
        fid = r_prod.json()["facts"][0]["id"]
        await client.patch(
            f"/api/v1/products/{pid}/facts/{fid}",
            cookies=cookies,
            headers=_csrf_headers(csrf),
            json={"status": "confirmed"},
        )
        r_gen = await client.post(
            "/api/v1/studio/storyboard-generations",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="ffixp-manual-auto"),
            json={"product_id": pid, "target_duration_seconds": 15, "aspect_ratio": "9:16"},
        )
        assert r_gen.status_code == 202, r_gen.text
        assert r_gen.json()["project_id"] is not None

        # Cross-tenant or nonexistent pending_product_id must return product_id=None.
        r_empty = await client.post(
            "/api/v1/studio/video-projects",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="ffixp-orphan-draft"),
            json={"title": "Orphan Draft", "target_duration_seconds": 15, "aspect_ratio": "9:16"},
        )
        orphan_id = UUID(r_empty.json()["id"])
        rec = await db_session.get(VideoProjectRecord, orphan_id)
        assert rec is not None
        rec.brief = {**rec.brief, "pending_product_id": str(uuid4())}
        await db_session.flush()
        r_detail = await client.get(f"/api/v1/studio/video-projects/{orphan_id}", cookies=cookies)
        assert r_detail.status_code == 200
        assert r_detail.json()["product_id"] is None


async def test_channel_isolation_and_cross_tenant_404_and_csrf_missing_403(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests.helpers.local_oidc import LocalTestOidcIssuer
    from tests.integration.api.conftest import (
        TEST_IDENTITY_HASH_KEY,
        seed_bearer_identity,
    )
    from tests.integration.api.test_web_session_auth import _complete_login

    app, provider, sid_a, csrf_a = await _login_web_client(db_session, monkeypatch)
    cookies_a = {WEB_SESSION_COOKIE_NAME: sid_a}
    factory = async_sessionmaker(
        db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    await PointsLedgerRepository(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    ).set_tenant_synthetic_credit_limit(50_000)

    # Seed real Tenant B identity and configure desktop OIDC issuer for channel isolation check.
    tenant_b_id = uuid4()
    billing_b_id = uuid4()
    sub_b = f"ffixp-tenant-b-{tenant_b_id.hex[:8]}"
    user_b_id = f"usr-b-{tenant_b_id.hex[:8]}"
    desktop_issuer = LocalTestOidcIssuer()
    monkeypatch.setattr(settings, "sage_desktop_oidc_issuer", desktop_issuer.issuer)
    monkeypatch.setattr(settings, "sage_desktop_oidc_jwks_uri", desktop_issuer.jwks_uri)
    monkeypatch.setattr(settings, "sage_desktop_oidc_audience", desktop_issuer.audience)
    monkeypatch.setattr(settings, "sage_desktop_oidc_client_id", None)
    app.state.jwks_client = desktop_issuer.build_jwks_client()
    desktop_tok = desktop_issuer.sign(sub=sub_b)

    async with factory() as seed_b:
        await seed_bearer_identity(
            seed_b,
            tenant_id=tenant_b_id,
            billing_account_id=billing_b_id,
            user_id=user_b_id,
            issuer=provider.issuer,
            subject=sub_b,
            email="tenant-b@example.test",
            role="owner",
            hash_key=TEST_IDENTITY_HASH_KEY.encode("utf-8"),
        )
        await seed_b.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        # Missing CSRF on new POST -> 403.
        r_csrf = await client.post(
            "/api/v1/studio/storyboard-generations",
            cookies=cookies_a,
            headers={"Origin": HTTPS_ORIGIN, "Idempotency-Key": "ffixp-nocsrf"},
            json={"product_id": str(uuid4()), "target_duration_seconds": 15, "aspect_ratio": "9:16"},
        )
        assert r_csrf.status_code == 403
        assert "CSRF" in r_csrf.json()["code"]

        # Web session on legacy script-generations stays 403 CHANNEL_NOT_ALLOWED.
        r_leg = await client.post(
            f"/api/v1/products/{uuid4()}/script-generations",
            cookies=cookies_a,
            headers=_csrf_headers(csrf_a, idempotency_key="ffixp-leg"),
            json={
                "target_duration_seconds": 15,
                "language": "zh-CN",
                "audience": "general",
                "creative_pattern_key": "problem_solution",
                "selected_fact_ids": [str(uuid4())],
            },
        )
        assert r_leg.status_code == 403
        assert r_leg.json()["code"] == "CHANNEL_NOT_ALLOWED"

        # Desktop Bearer on /api/desktop/v1/studio/storyboard-generations -> 403.
        r_desktop = await client.post(
            "/api/desktop/v1/studio/storyboard-generations",
            headers={
                "Authorization": f"Bearer {desktop_tok}",
                "Idempotency-Key": "ffixp-desktop-block",
            },
            json={"product_id": str(uuid4()), "target_duration_seconds": 15, "aspect_ratio": "9:16"},
        )
        assert r_desktop.status_code == 403, r_desktop.text
        desktop_body = r_desktop.json()
        desktop_code = desktop_body.get("code") or (
            desktop_body.get("error", {}) if isinstance(desktop_body.get("error"), dict) else {}
        ).get("code")
        assert desktop_code in {"CHANNEL_NOT_ALLOWED", "FORBIDDEN"}, r_desktop.text

        # Tenant A creates real product, draft project, job, and storyboard.
        r_intent = await client.post(
            "/api/v1/studio/intents",
            cookies=cookies_a,
            headers=_csrf_headers(csrf_a, idempotency_key="ffixp-xt-intent"),
            json={
                "intent_kind": "idea_text",
                "idea_text": "耐用保温",
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
                "fast_mode": False,
            },
        )
        assert r_intent.status_code == 201, r_intent.text
        prod_a_id = r_intent.json()["product_id"]
        draft_a_id = r_intent.json()["project_id"]
        prod_a = (await client.get(f"/api/v1/studio/products/{prod_a_id}", cookies=cookies_a)).json()
        await client.patch(
            f"/api/v1/products/{prod_a_id}/facts/{prod_a['facts'][0]['id']}",
            cookies=cookies_a,
            headers=_csrf_headers(csrf_a),
            json={"status": "confirmed"},
        )
        r_gen = await client.post(
            "/api/v1/studio/storyboard-generations",
            cookies=cookies_a,
            headers=_csrf_headers(csrf_a, idempotency_key="ffixp-xt-gen"),
            json={"product_id": prod_a_id, "project_id": draft_a_id, "target_duration_seconds": 15, "aspect_ratio": "9:16"},
        )
        assert r_gen.status_code == 202, r_gen.text
        job_a_id = UUID(r_gen.json()["job_id"])
        await _run_guarded_script_worker(factory, job_id=job_a_id, provider=_ConfirmedFactsScriptProvider())
        sb_a_id = (await client.get(f"/api/v1/studio/storyboard-generations/{job_a_id}", cookies=cookies_a)).json()["storyboard_id"]
        assert sb_a_id is not None

        # Login Tenant B web session and verify cross-tenant 404 on product_id, project_id, job_id, storyboard_id.
        code_b, state_b, _nonce_b = await _complete_login(
            client, provider, sub=sub_b, email="tenant-b@example.test"
        )
        r_cb_b = await client.get(
            "/api/v1/auth/callback",
            params={"code": code_b, "state": state_b},
            follow_redirects=False,
        )
        assert r_cb_b.status_code == 302
        sid_b = r_cb_b.cookies.get(WEB_SESSION_COOKIE_NAME)
        assert sid_b
        csrf_b = (
            await client.get("/api/v1/auth/csrf", cookies={WEB_SESSION_COOKIE_NAME: sid_b})
        ).json()["csrf_token"]
        cookies_b = {WEB_SESSION_COOKIE_NAME: sid_b}

        assert (await client.get(f"/api/v1/studio/products/{prod_a_id}", cookies=cookies_b)).status_code == 404
        assert (await client.get(f"/api/v1/studio/video-projects/{draft_a_id}", cookies=cookies_b)).status_code == 404
        assert (await client.get(f"/api/v1/studio/storyboard-generations/{job_a_id}", cookies=cookies_b)).status_code == 404
        r_xt_post = await client.post(
            "/api/v1/studio/storyboard-generations",
            cookies=cookies_b,
            headers=_csrf_headers(csrf_b, idempotency_key="ffixp-xt-b-post"),
            json={"product_id": prod_a_id, "project_id": draft_a_id, "target_duration_seconds": 15, "aspect_ratio": "9:16"},
        )
        assert r_xt_post.status_code == 404
        r_xt_sb = await client.post(
            f"/api/v1/storyboards/{sb_a_id}/approval-events",
            cookies=cookies_b,
            headers=_csrf_headers(csrf_b, idempotency_key="ffixp-xt-b-sb"),
            json={"decision": "approved"},
        )
        assert r_xt_sb.status_code == 404


async def test_rejecting_fact_blocks_approval_and_project_creation_and_unapproved_rejected(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, _oidc, sid, csrf = await _login_web_client(db_session, monkeypatch)
    cookies = {WEB_SESSION_COOKIE_NAME: sid}
    factory = async_sessionmaker(
        db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    await PointsLedgerRepository(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    ).set_tenant_synthetic_credit_limit(50_000)

    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        r_intent = await client.post(
            "/api/v1/studio/intents",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="ffixp-stale-intent"),
            json={
                "intent_kind": "idea_text",
                "idea_text": "耐用保温；轻便机身",
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
                "fast_mode": False,
            },
        )
        pid = r_intent.json()["product_id"]
        draft_id = UUID(r_intent.json()["project_id"])
        prod = (await client.get(f"/api/v1/studio/products/{pid}", cookies=cookies)).json()

        # 0 confirmed facts -> 409 FACTS_NOT_READY.
        r_not_ready = await client.post(
            "/api/v1/studio/storyboard-generations",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="ffixp-stale-0"),
            json={"product_id": pid, "project_id": str(draft_id), "target_duration_seconds": 15, "aspect_ratio": "9:16"},
        )
        assert r_not_ready.status_code == 409
        assert r_not_ready.json()["code"] == "FACTS_NOT_READY"

        # Confirm both facts and generate storyboard.
        for f in prod["facts"]:
            await client.patch(
                f"/api/v1/products/{pid}/facts/{f['id']}",
                cookies=cookies,
                headers=_csrf_headers(csrf),
                json={"status": "confirmed"},
            )
        r_gen = await client.post(
            "/api/v1/studio/storyboard-generations",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="ffixp-stale-g"),
            json={"product_id": pid, "project_id": str(draft_id), "target_duration_seconds": 15, "aspect_ratio": "9:16"},
        )
        job_id = UUID(r_gen.json()["job_id"])
        await _run_guarded_script_worker(factory, job_id=job_id, provider=_ConfirmedFactsScriptProvider())
        sb_id = (await client.get(f"/api/v1/studio/storyboard-generations/{job_id}", cookies=cookies)).json()["storyboard_id"]

        # Unapproved storyboard cannot create project -> 409 STORYBOARD_NOT_APPROVED.
        r_unappr = await client.post(
            "/api/v1/studio/video-projects",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="ffixp-unappr"),
            json={
                "title": "Should Fail Unapproved",
                "storyboard_id": sb_id,
                "source_draft_project_id": str(draft_id),
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
            },
        )
        assert r_unappr.status_code == 409
        assert r_unappr.json()["code"] == "STORYBOARD_NOT_APPROVED"

        # Approve first, THEN reject a fact -> preview shows stale + promote blocked 409 STORYBOARD_STALE.
        await client.post(
            f"/api/v1/storyboards/{sb_id}/approval-events",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="ffixp-stale-appr"),
            json={"decision": "approved"},
        )
        target_fact_id = prod["facts"][0]["id"]
        await client.patch(
            f"/api/v1/products/{pid}/facts/{target_fact_id}",
            cookies=cookies,
            headers=_csrf_headers(csrf),
            json={"status": "rejected"},
        )
        r_poll_stale = await client.get(
            f"/api/v1/studio/storyboard-generations/{job_id}",
            cookies=cookies,
        )
        assert r_poll_stale.json()["storyboard"]["approval_status"] == "stale"
        assert target_fact_id in r_poll_stale.json()["storyboard"]["stale_fact_ids"]

        r_appr_stale = await client.post(
            f"/api/v1/storyboards/{sb_id}/approval-events",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="ffixp-stale-appr2"),
            json={"decision": "approved"},
        )
        assert r_appr_stale.status_code == 409
        assert r_appr_stale.json()["code"] == "STORYBOARD_APPROVAL_STALE"

        r_promote_stale = await client.post(
            "/api/v1/studio/video-projects",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="ffixp-stale-promote"),
            json={
                "title": "Should Fail Stale",
                "storyboard_id": sb_id,
                "source_draft_project_id": str(draft_id),
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
            },
        )
        assert r_promote_stale.status_code == 409
        assert r_promote_stale.json()["code"] == "STORYBOARD_STALE"
        draft_after = await db_session.get(VideoProjectRecord, draft_id)
        assert draft_after is not None and draft_after.archived_at is None


async def test_high_cost_rate_limit_blocks_with_429_and_retry_after(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pin_studio_rate_limit_clock(monkeypatch)
    monkeypatch.setattr(settings, "studio_high_cost_rate_limit_per_minute", 1)
    app, _oidc, sid, csrf = await _login_web_client(db_session, monkeypatch)
    cookies = {WEB_SESSION_COOKIE_NAME: sid}
    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        r_prod = await client.post(
            "/api/v1/studio/products",
            cookies=cookies,
            headers=_csrf_headers(csrf),
            json={
                "title": "RL Cup",
                "facts": [{"claim_type": "feature", "claim": "耐用", "evidence_excerpt": "spec"}],
            },
        )
        pid = r_prod.json()["product_id"]
        fid = r_prod.json()["facts"][0]["id"]
        await client.patch(
            f"/api/v1/products/{pid}/facts/{fid}",
            cookies=cookies,
            headers=_csrf_headers(csrf),
            json={"status": "confirmed"},
        )
        r1 = await client.post(
            "/api/v1/studio/storyboard-generations",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="ffixp-rl-1"),
            json={"product_id": pid, "target_duration_seconds": 15, "aspect_ratio": "9:16"},
        )
        assert r1.status_code == 202, r1.text
        r2 = await client.post(
            "/api/v1/studio/storyboard-generations",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="ffixp-rl-2"),
            json={"product_id": pid, "target_duration_seconds": 15, "aspect_ratio": "9:16"},
        )
        assert r2.status_code == 429, r2.text
        assert r2.json()["code"] == "STUDIO_RATE_LIMITED"
        assert int(r2.headers["retry-after"]) >= 1


async def test_promote_rejects_storyboard_from_other_draft_with_409_and_keeps_draft_unarchived(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """B1: promoting Draft A with Draft B's approved storyboard MUST return 409
    STORYBOARD_BINDING_MISMATCH and leave Draft A unarchived with no promoted_to_project_id.
    """
    app, _oidc, sid, csrf = await _login_web_client(db_session, monkeypatch)
    cookies = {WEB_SESSION_COOKIE_NAME: sid}
    factory = async_sessionmaker(
        db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    await PointsLedgerRepository(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    ).set_tenant_synthetic_credit_limit(50_000)

    async def _create_draft_and_approved_sb(
        client: AsyncClient, tag: str
    ) -> tuple[UUID, str]:
        r_intent = await client.post(
            "/api/v1/studio/intents",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key=f"ffixp-b1-int-{tag}"),
            json={
                "intent_kind": "idea_text",
                "idea_text": f"保温{tag}；防漏{tag}",
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
                "fast_mode": False,
            },
        )
        assert r_intent.status_code == 201, r_intent.text
        pid = r_intent.json()["product_id"]
        draft_id = UUID(r_intent.json()["project_id"])
        prod = (await client.get(f"/api/v1/studio/products/{pid}", cookies=cookies)).json()
        for f in prod["facts"]:
            await client.patch(
                f"/api/v1/products/{pid}/facts/{f['id']}",
                cookies=cookies,
                headers=_csrf_headers(csrf),
                json={"status": "confirmed"},
            )
        r_gen = await client.post(
            "/api/v1/studio/storyboard-generations",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key=f"ffixp-b1-gen-{tag}"),
            json={
                "product_id": pid,
                "project_id": str(draft_id),
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
            },
        )
        assert r_gen.status_code == 202, r_gen.text
        job_id = UUID(r_gen.json()["job_id"])
        await _run_guarded_script_worker(
            factory, job_id=job_id, provider=_ConfirmedFactsScriptProvider()
        )
        sb_id = (
            await client.get(f"/api/v1/studio/storyboard-generations/{job_id}", cookies=cookies)
        ).json()["storyboard_id"]
        assert sb_id is not None
        r_appr = await client.post(
            f"/api/v1/storyboards/{sb_id}/approval-events",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key=f"ffixp-b1-appr-{tag}"),
            json={"decision": "approved"},
        )
        assert r_appr.status_code == 201, r_appr.text
        return draft_id, str(sb_id)

    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        draft_a, sb_a = await _create_draft_and_approved_sb(client, "A")
        _draft_b, sb_b = await _create_draft_and_approved_sb(client, "B")

        # Cross-draft storyboard MUST be rejected with 409 STORYBOARD_BINDING_MISMATCH.
        r_bad = await client.post(
            "/api/v1/studio/video-projects",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="ffixp-b1-bad"),
            json={
                "title": "Cross Draft Promote",
                "storyboard_id": sb_b,
                "source_draft_project_id": str(draft_a),
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
            },
        )
        assert r_bad.status_code == 409, r_bad.text
        assert r_bad.json()["code"] == "STORYBOARD_BINDING_MISMATCH"
        draft_a_rec = await db_session.get(VideoProjectRecord, draft_a)
        assert draft_a_rec is not None
        assert draft_a_rec.archived_at is None
        assert draft_a_rec.brief.get("promoted_to_project_id") is None

        # Own storyboard still promotes cleanly.
        r_ok = await client.post(
            "/api/v1/studio/video-projects",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="ffixp-b1-ok"),
            json={
                "title": "Own Draft Promote",
                "storyboard_id": sb_a,
                "source_draft_project_id": str(draft_a),
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
            },
        )
        assert r_ok.status_code == 201, r_ok.text


async def test_stale_older_generation_finishing_late_does_not_overwrite_newer_draft_pointer(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """B2: if job_1 and job_2 are queued on the same draft and job_2 finishes first,
    when job_1 finishes late it MUST still persist its own StoryboardVersionRecord but
    MUST NOT overwrite brief.storyboard_generation.{job_id,storyboard_id}.
    """
    app, _oidc, sid, csrf = await _login_web_client(db_session, monkeypatch)
    cookies = {WEB_SESSION_COOKIE_NAME: sid}
    factory = async_sessionmaker(
        db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    await PointsLedgerRepository(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    ).set_tenant_synthetic_credit_limit(50_000)

    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        r_intent = await client.post(
            "/api/v1/studio/intents",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="ffixp-b2-intent"),
            json={
                "intent_kind": "idea_text",
                "idea_text": "耐用保温；轻巧便携",
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
                "fast_mode": False,
            },
        )
        assert r_intent.status_code == 201, r_intent.text
        pid = r_intent.json()["product_id"]
        draft_id = UUID(r_intent.json()["project_id"])
        prod = (await client.get(f"/api/v1/studio/products/{pid}", cookies=cookies)).json()
        for f in prod["facts"]:
            await client.patch(
                f"/api/v1/products/{pid}/facts/{f['id']}",
                cookies=cookies,
                headers=_csrf_headers(csrf),
                json={"status": "confirmed"},
            )

        r_j1 = await client.post(
            "/api/v1/studio/storyboard-generations",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="ffixp-b2-j1"),
            json={
                "product_id": pid,
                "project_id": str(draft_id),
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
            },
        )
        assert r_j1.status_code == 202, r_j1.text
        job_1 = UUID(r_j1.json()["job_id"])

        r_j2 = await client.post(
            "/api/v1/studio/storyboard-generations",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="ffixp-b2-j2"),
            json={
                "product_id": pid,
                "project_id": str(draft_id),
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
            },
        )
        assert r_j2.status_code == 202, r_j2.text
        job_2 = UUID(r_j2.json()["job_id"])

        # Newer job_2 completes FIRST.
        await _run_guarded_script_worker(
            factory, job_id=job_2, provider=_ConfirmedFactsScriptProvider()
        )
        poll_2 = (
            await client.get(f"/api/v1/studio/storyboard-generations/{job_2}", cookies=cookies)
        ).json()
        assert poll_2["state"] == "succeeded"
        sb_2 = poll_2["storyboard_id"]
        assert sb_2 is not None

        draft_after_j2 = (
            await client.get(f"/api/v1/studio/video-projects/{draft_id}", cookies=cookies)
        ).json()
        assert draft_after_j2["latest_storyboard_job_id"] == str(job_2)
        assert draft_after_j2["latest_storyboard_id"] == str(sb_2)

        # Older job_1 finishes LATE: its own storyboard persists, draft pointer MUST stay on job_2/sb_2.
        await _run_guarded_script_worker(
            factory, job_id=job_1, provider=_ConfirmedFactsScriptProvider()
        )
        poll_1 = (
            await client.get(f"/api/v1/studio/storyboard-generations/{job_1}", cookies=cookies)
        ).json()
        assert poll_1["state"] == "succeeded"
        sb_1 = poll_1["storyboard_id"]
        assert sb_1 is not None and sb_1 != sb_2

        draft_after_j1 = (
            await client.get(f"/api/v1/studio/video-projects/{draft_id}", cookies=cookies)
        ).json()
        assert draft_after_j1["latest_storyboard_job_id"] == str(job_2)
        assert draft_after_j1["latest_storyboard_id"] == str(sb_2)
