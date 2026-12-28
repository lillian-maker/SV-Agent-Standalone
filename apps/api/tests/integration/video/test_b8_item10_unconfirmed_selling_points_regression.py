"""B8 Item 10 regression tests: unconfirmed/rejected selling points never leak to visible copy.

Retains all 4 repro cases from design-gate verification (now passing as regressions)
plus 1 end-to-end happy path: idea_text (3 claims) -> confirm 2 -> run to final MP4/SRT
verifying ONLY the 2 confirmed claims appear and the 3rd unconfirmed claim does not.

NOTE on `sell_price_card_version=None`:
On c336891, `points_ledger.py:1498-1505` quotes `text`/`image` operations as 0 sell credits
(`text:included`), which triggers B4's D-75 guard `COST_CAP_EXCEEDED` in `reserve_sell`.
Per coordinator approval, B8 does NOT fix that out-of-scope billing bug; instead these
regression tests clear `sell_price_card_version` ONLY to isolate and prove that fact-gate
and selling-points filtering work even after the out-of-scope `COST_CAP_EXCEEDED` bug is fixed.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.video_project_models import VideoProjectRecord
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.application.video_project_executor import (
    VideoProjectStepExecutor,
    _text_prompt,
    _video_prompt,
)
from app.application.video_project_facts import (
    load_pending_product_confirmed_bundle,
    verify_bound_facts_for_update,
)
from app.application.video_project_journal import DbVideoProjectStepJournal
from app.domain.identity.web_session import WEB_SESSION_COOKIE_NAME
from app.domain.video.projects import FactBindingMode, VideoProject, VideoStepStatus
from app.domain.video.scenes import SceneKey, StepKey
from app.ports.media_assembly import MediaAssemblyRequest, MediaAssemblyResult
from app.ports.media_intake import DownloadedMedia, MediaProbeResult
from app.ports.media_quality import MediaQualityResult
from app.ports.text_provider import TextGenerationRequest, TextGenerationResult
from app.ports.tts_provider import TtsRequest, TtsResult
from app.ports.video_provider import VideoGenerationRequest, VideoSubmission, VideoTaskStatus
from tests.integration.api.test_studio_b3_contracts import _csrf_headers, _login_web_client
from tests.integration.api.test_web_session_auth import HTTPS_ORIGIN
from tests.integration.conftest import SYNTHETIC_TEST_TENANT_ID


class _EchoSellingPointsTextProvider:
    """Fake LLM returning bound-compatible JSON using only allowed facts (or provided claims)."""

    provider_label = "fake_text"

    def __init__(
        self,
        echoed_claims: list[str],
        *,
        supported_fact_ids: list[str] | None = None,
    ) -> None:
        self._echoed_claims = echoed_claims
        self._supported_fact_ids = supported_fact_ids or []
        self.captured_prompts: list[str] = []

    async def generate(self, request: TextGenerationRequest) -> TextGenerationResult:
        self.captured_prompts.append(request.user_prompt)
        claim_text = " ".join(self._echoed_claims)
        if self._supported_fact_ids and len(self._echoed_claims) == len(self._supported_fact_ids):
            shots = [
                {
                    "index": idx,
                    "duration_seconds": 5,
                    "visual": "Product close-up on table",
                    "voiceover": claim,
                    "product_claims": [claim],
                    "supported_fact_ids": [fid],
                }
                for idx, (claim, fid) in enumerate(
                    zip(self._echoed_claims, self._supported_fact_ids, strict=True), start=1
                )
            ]
        else:
            shot: dict[str, Any] = {
                "index": 1,
                "duration_seconds": 5,
                "visual": "Product close-up on table",
                "voiceover": claim_text,
            }
            if self._supported_fact_ids:
                shot["product_claims"] = [claim_text]
                shot["supported_fact_ids"] = list(self._supported_fact_ids)
            shots = [shot]
        payload: dict[str, Any] = {
            "voiceover": claim_text,
            "shots": shots,
            "summary": "regression script",
            "items": [],
            "notes": "regression notes",
        }
        return TextGenerationResult(
            model="fake-text-v1",
            content=json.dumps(payload, ensure_ascii=False),
            usage={"prompt_tokens": 20, "completion_tokens": 20},
        )


class _RecordingTtsProvider:
    provider_label = "fake_tts"

    def __init__(self) -> None:
        self.texts: list[str] = []

    async def synthesize(self, request: TtsRequest) -> TtsResult:
        self.texts.append(request.text)
        return TtsResult(
            model="fake-tts-v1",
            audio=b"fake-mp3-bytes",
            mime_type="audio/mpeg",
            duration_seconds=3.0,
        )


class _UnusedVideoProvider:
    provider_label = "fake_video"

    async def submit(self, request: VideoGenerationRequest) -> VideoSubmission:
        raise AssertionError("video submit should not run in this regression test")

    async def get_status(self, submission: VideoSubmission) -> VideoTaskStatus:
        raise AssertionError("video get_status should not run in this regression test")


class _StubIntake:
    async def download(self, _url: str, _dest: Path) -> DownloadedMedia:
        raise AssertionError("intake download should not run in this regression test")


class _StubProbe:
    async def probe(self, _media: DownloadedMedia) -> MediaProbeResult:
        return MediaProbeResult(
            duration_seconds=10.0,
            width=720,
            height=1280,
            video_codec="h264",
            has_audio=True,
        )


class _RecordingAssembler:
    def __init__(self) -> None:
        self.subtitle_texts: list[str] = []

    async def compose(self, request: MediaAssemblyRequest) -> MediaAssemblyResult:
        if request.subtitles_path is not None and request.subtitles_path.is_file():
            self.subtitle_texts.append(request.subtitles_path.read_text(encoding="utf-8"))
        request.output_path.parent.mkdir(parents=True, exist_ok=True)
        content = b"fake-mp4-bytes"
        request.output_path.write_bytes(content)
        return MediaAssemblyResult(
            path=request.output_path,
            sha256=hashlib.sha256(content).hexdigest(),
            size_bytes=len(content),
            duration_seconds=5.0,
            width=request.width,
            height=request.height,
            video_codec="h264",
            has_audio=True,
        )


class _StubQualityProbe:
    async def measure(self, _path: Path) -> MediaQualityResult:
        return MediaQualityResult(
            mean_volume_db=-18.0,
            max_volume_db=-1.0,
            silence_seconds=0.0,
            black_seconds=0.0,
            has_audio=True,
        )


def _advance_to_step(project: VideoProject, target: StepKey) -> VideoProject:
    idx = next(i for i, step in enumerate(project.steps) if step.key is target)
    return replace(project, current_step_index=idx)


def _with_step_output(project: VideoProject, step_key: StepKey, output: dict[str, Any]) -> VideoProject:
    steps = list(project.steps)
    for i, step in enumerate(steps):
        if step.key is step_key:
            steps[i] = replace(
                step,
                status=VideoStepStatus.COMPLETED,
                output=output,
                error_code=None,
                error_message=None,
                finished_at=datetime.now(UTC),
            )
            break
    return replace(project, steps=tuple(steps))


async def _run_scripts_tts_assemble_and_collect_leaks(
    *,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    project: VideoProject,
    echoed_claims: list[str],
    forbidden_claims: list[str],
    supported_fact_ids: list[str] | None = None,
) -> dict[str, Any]:
    async def _allow_paid(_op: str) -> None:
        return None

    monkeypatch.setattr(
        "app.application.video_project_executor.ensure_paid_calls_enabled",
        _allow_paid,
    )

    factory = async_sessionmaker(db_session.bind, expire_on_commit=False)
    async with factory() as s, s.begin():
        await PointsLedgerRepository(
            s, tenant_id=SYNTHETIC_TEST_TENANT_ID
        ).set_tenant_synthetic_credit_limit(50_000)

    async def _fact_loader(target_project: VideoProject) -> Any:
        async with factory() as fs:
            if target_project.fact_binding_mode is FactBindingMode.BOUND:
                return await verify_bound_facts_for_update(fs, target_project)
            return await load_pending_product_confirmed_bundle(fs, target_project)

    journal = DbVideoProjectStepJournal(factory, tenant_id=SYNTHETIC_TEST_TENANT_ID)
    text_provider = _EchoSellingPointsTextProvider(
        echoed_claims, supported_fact_ids=supported_fact_ids
    )
    tts_provider = _RecordingTtsProvider()
    assembler = _RecordingAssembler()

    executor = VideoProjectStepExecutor(
        text_provider=text_provider,
        video_provider=_UnusedVideoProvider(),
        tts_provider=tts_provider,
        default_voice_id="voice-test-1",
        intake=_StubIntake(),
        probe=_StubProbe(),
        assembler=assembler,
        journal=journal,
        output_root=tmp_path,
        quality_probe=_StubQualityProbe(),
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        require_tenant_for_paths=True,
        fact_loader=_fact_loader,
    )

    result: dict[str, Any] = {
        "fact_binding_mode": project.fact_binding_mode.value,
        "brief_selling_points": list(project.brief.get("selling_points") or []),
        "prompt_contains_forbidden": [],
        "tts_texts": [],
        "tts_contains_forbidden": [],
        "subtitle_texts": [],
        "subtitle_contains_forbidden": [],
        "blocked_at_step": None,
        "blocked_code": None,
    }

    cur = _advance_to_step(project, StepKey.SCRIPTS)
    scripts_prompt = _text_prompt(cur, cur.current_step)
    result["prompt_contains_forbidden"] = [c for c in forbidden_claims if c in scripts_prompt]
    try:
        scripts_out = await executor.execute(cur, cur.current_step)
    except Exception as exc:  # noqa: BLE001
        result["blocked_at_step"] = StepKey.SCRIPTS.value
        result["blocked_code"] = getattr(exc, "code", type(exc).__name__)
        result["blocked_message"] = str(exc)
        return result
    result["scripts_prompt_captured"] = text_provider.captured_prompts
    result["scripts_output"] = scripts_out
    cur = _with_step_output(cur, StepKey.SCRIPTS, scripts_out)

    cur = _advance_to_step(cur, StepKey.TTS_AUDIO)
    try:
        tts_out = await executor.execute(cur, cur.current_step)
    except Exception as exc:  # noqa: BLE001
        result["blocked_at_step"] = StepKey.TTS_AUDIO.value
        result["blocked_code"] = getattr(exc, "code", type(exc).__name__)
        return result
    result["tts_texts"] = list(tts_provider.texts)
    joined_tts = "\n".join(tts_provider.texts)
    result["tts_contains_forbidden"] = [c for c in forbidden_claims if c in joined_tts]
    cur = _with_step_output(cur, StepKey.TTS_AUDIO, tts_out)

    clip_dir = tmp_path / "tenants" / str(SYNTHETIC_TEST_TENANT_ID) / str(project.id) / "clips"
    clip_dir.mkdir(parents=True, exist_ok=True)
    clip_file = clip_dir / "seedance_clips.mp4"
    clip_file.write_bytes(b"fake-clip")
    clip_rel = str(clip_file.relative_to(tmp_path))
    cur = _with_step_output(
        cur,
        StepKey.SEEDANCE_CLIPS,
        {
            "step": StepKey.SEEDANCE_CLIPS.value,
            "data": {"storage_path": clip_rel, "duration_seconds": 10.0},
        },
    )
    cur = _advance_to_step(cur, StepKey.ASSEMBLE_FINAL)
    try:
        await executor.execute(cur, cur.current_step)
    except Exception as exc:  # noqa: BLE001
        result["blocked_at_step"] = StepKey.ASSEMBLE_FINAL.value
        result["blocked_code"] = getattr(exc, "code", type(exc).__name__)
        return result
    result["subtitle_texts"] = list(assembler.subtitle_texts)
    joined_subs = "\n".join(assembler.subtitle_texts)
    result["subtitle_contains_forbidden"] = [c for c in forbidden_claims if c in joined_subs]
    return result


async def test_studio_create_project_only_proposed_and_rejected_facts_blocked(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Regression #1: studio.py filters unconfirmed/rejected facts & executor blocks FACT_NOT_CONFIRMED."""
    app, _provider, sid, csrf = await _login_web_client(db_session, monkeypatch)
    cookies = {WEB_SESSION_COOKIE_NAME: sid}
    proposed_claim = "UNCONFIRMED_CLAIM_99_ALLERGY_FREE"
    rejected_claim = "REJECTED_CLAIM_INSTANT_CURE"

    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        r_prod = await client.post(
            "/api/v1/studio/products",
            cookies=cookies,
            headers=_csrf_headers(csrf),
            json={
                "title": "Demo Air Purifier",
                "facts": [
                    {"claim_type": "feature", "claim": proposed_claim, "evidence_excerpt": "draft"},
                    {"claim_type": "feature", "claim": rejected_claim, "evidence_excerpt": "bad"},
                ],
            },
        )
        assert r_prod.status_code == 201, r_prod.text
        prod = r_prod.json()
        rejected_fact_id = next(f["id"] for f in prod["facts"] if f["claim"] == rejected_claim)
        r_rej = await client.patch(
            f"/api/v1/products/{prod['product_id']}/facts/{rejected_fact_id}",
            cookies=cookies,
            headers=_csrf_headers(csrf),
            json={"status": "rejected"},
        )
        assert r_rej.status_code == 200, r_rej.text

        r_proj = await client.post(
            "/api/v1/studio/video-projects",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="b8-item10-reg-1"),
            json={
                "title": "Air Purifier Launch",
                "product_id": prod["product_id"],
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
                "fast_mode": False,
            },
        )
        assert r_proj.status_code == 201, r_proj.text
        project_id = UUID(r_proj.json()["id"])

    project = await VideoProjectRepository(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    ).get(project_id)
    assert project is not None
    assert project.scene is SceneKey.S1_PRODUCT_DIRECT
    assert project.brief.get("selling_points") == []

    res = await _run_scripts_tts_assemble_and_collect_leaks(
        db_session=db_session,
        monkeypatch=monkeypatch,
        tmp_path=tmp_path,
        project=project,
        echoed_claims=[proposed_claim, rejected_claim],
        forbidden_claims=[proposed_claim, rejected_claim],
    )
    assert res["prompt_contains_forbidden"] == []
    assert res["blocked_at_step"] == "scripts"
    assert res["blocked_code"] == "FACT_NOT_CONFIRMED"
    assert res["tts_contains_forbidden"] == []
    assert res["subtitle_contains_forbidden"] == []


async def test_legacy_unversioned_exempt_project_blocks_unconfirmed_selling_points(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Regression #1b: clears sell_price_card_version to isolate fact_gate from B4's text=0 COST_CAP_EXCEEDED."""
    app, _provider, sid, csrf = await _login_web_client(db_session, monkeypatch)
    cookies = {WEB_SESSION_COOKIE_NAME: sid}
    proposed_claim = "UNCONFIRMED_CLAIM_99_ALLERGY_FREE"
    rejected_claim = "REJECTED_CLAIM_INSTANT_CURE"

    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        r_prod = await client.post(
            "/api/v1/studio/products",
            cookies=cookies,
            headers=_csrf_headers(csrf),
            json={
                "title": "Demo Air Purifier",
                "facts": [
                    {"claim_type": "feature", "claim": proposed_claim, "evidence_excerpt": "draft"},
                    {"claim_type": "feature", "claim": rejected_claim, "evidence_excerpt": "bad"},
                ],
            },
        )
        assert r_prod.status_code == 201, r_prod.text
        prod = r_prod.json()
        rejected_fact_id = next(f["id"] for f in prod["facts"] if f["claim"] == rejected_claim)
        await client.patch(
            f"/api/v1/products/{prod['product_id']}/facts/{rejected_fact_id}",
            cookies=cookies,
            headers=_csrf_headers(csrf),
            json={"status": "rejected"},
        )
        r_proj = await client.post(
            "/api/v1/studio/video-projects",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="b8-item10-reg-1b"),
            json={
                "title": "Air Purifier Launch Legacy",
                "product_id": prod["product_id"],
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
                "fast_mode": False,
            },
        )
        assert r_proj.status_code == 201, r_proj.text
        project_id = UUID(r_proj.json()["id"])

    # Clear sell_price_card_version ONLY to bypass out-of-scope B4 text=0 COST_CAP_EXCEEDED bug
    # (COST_CAP 修复后移除) and prove that unconfirmed/rejected claims are blocked by FACT_NOT_CONFIRMED.
    await db_session.execute(
        update(VideoProjectRecord)
        .where(VideoProjectRecord.id == project_id)
        .values(sell_price_card_version=None)
    )
    await db_session.commit()

    project = await VideoProjectRepository(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    ).get(project_id)
    assert project is not None

    res = await _run_scripts_tts_assemble_and_collect_leaks(
        db_session=db_session,
        monkeypatch=monkeypatch,
        tmp_path=tmp_path,
        project=project,
        echoed_claims=[proposed_claim, rejected_claim],
        forbidden_claims=[proposed_claim, rejected_claim],
    )
    assert res["blocked_at_step"] == "scripts"
    assert res["blocked_code"] == "FACT_NOT_CONFIRMED"
    assert res["tts_contains_forbidden"] == []
    assert res["subtitle_contains_forbidden"] == []


async def test_studio_intent_idea_text_proposed_claims_blocked_before_confirmation(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Regression #2: studio_intents keeps proposed claims out of brief and executor blocks until confirmed."""
    app, _provider, sid, csrf = await _login_web_client(db_session, monkeypatch)
    cookies = {WEB_SESSION_COOKIE_NAME: sid}
    proposed_claim = "PROPOSED_INTENT_SILENT_MOTOR_30DB"

    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        r_intent = await client.post(
            "/api/v1/studio/intents",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="b8-item10-reg-2"),
            json={
                "intent_kind": "idea_text",
                "idea_text": proposed_claim,
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
                "fast_mode": False,
            },
        )
        assert r_intent.status_code == 201, r_intent.text
        project_id = UUID(r_intent.json()["project_id"])

    project = await VideoProjectRepository(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    ).get(project_id)
    assert project is not None
    assert project.brief.get("selling_points") == []
    # Item #17: neutral title before confirmation & fallback video prompt never leaks claims.
    assert proposed_claim not in project.title
    assert proposed_claim not in _video_prompt(project)

    res = await _run_scripts_tts_assemble_and_collect_leaks(
        db_session=db_session,
        monkeypatch=monkeypatch,
        tmp_path=tmp_path,
        project=project,
        echoed_claims=[proposed_claim],
        forbidden_claims=[proposed_claim],
    )
    assert res["prompt_contains_forbidden"] == []
    assert res["blocked_at_step"] == "scripts"
    assert res["blocked_code"] == "FACT_NOT_CONFIRMED"
    assert res["tts_contains_forbidden"] == []
    assert res["subtitle_contains_forbidden"] == []


async def test_studio_create_project_mixed_confirmed_and_proposed_does_not_pollute_brief_or_prompt(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression #3: mixed product puts ONLY confirmed non-promotion claims into brief.selling_points."""
    app, _provider, sid, csrf = await _login_web_client(db_session, monkeypatch)
    cookies = {WEB_SESSION_COOKIE_NAME: sid}
    confirmed_claim = "CONFIRMED_BATTERY_24H"
    proposed_claim = "UNCONFIRMED_WATERPROOF_100M"
    rejected_claim = "REJECTED_LIFETIME_FREE"

    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        r_prod = await client.post(
            "/api/v1/studio/products",
            cookies=cookies,
            headers=_csrf_headers(csrf),
            json={
                "title": "Demo Smart Watch",
                "facts": [
                    {"claim_type": "feature", "claim": confirmed_claim, "evidence_excerpt": "spec"},
                    {"claim_type": "feature", "claim": proposed_claim, "evidence_excerpt": "draft"},
                    {"claim_type": "feature", "claim": rejected_claim, "evidence_excerpt": "bad"},
                ],
            },
        )
        assert r_prod.status_code == 201, r_prod.text
        prod = r_prod.json()
        confirmed_id = next(f["id"] for f in prod["facts"] if f["claim"] == confirmed_claim)
        rejected_id = next(f["id"] for f in prod["facts"] if f["claim"] == rejected_claim)

        await client.patch(
            f"/api/v1/products/{prod['product_id']}/facts/{confirmed_id}",
            cookies=cookies,
            headers=_csrf_headers(csrf),
            json={"status": "confirmed"},
        )
        await client.patch(
            f"/api/v1/products/{prod['product_id']}/facts/{rejected_id}",
            cookies=cookies,
            headers=_csrf_headers(csrf),
            json={"status": "rejected"},
        )
        r_proj = await client.post(
            "/api/v1/studio/video-projects",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="b8-item10-reg-3"),
            json={
                "title": "Smart Watch Promo",
                "product_id": prod["product_id"],
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
                "fast_mode": False,
            },
        )
        assert r_proj.status_code == 201, r_proj.text
        project_id = UUID(r_proj.json()["id"])

    project = await VideoProjectRepository(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    ).get(project_id)
    assert project is not None
    assert list(project.brief.get("selling_points") or []) == [confirmed_claim]
    prompt = _text_prompt(_advance_to_step(project, StepKey.SCRIPTS), project.steps[1])
    assert confirmed_claim in prompt
    assert proposed_claim not in prompt
    assert rejected_claim not in prompt


async def test_idea_text_confirm_two_of_three_claims_runs_to_final_only_confirmed_appear(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Coordinator condition #1: idea_text 3 claims -> confirm 2 -> full pipeline outputs only 2."""
    app, _provider, sid, csrf = await _login_web_client(db_session, monkeypatch)
    cookies = {WEB_SESSION_COOKIE_NAME: sid}
    claim_1 = "续航长达24小时"
    claim_2 = "轻盈机身仅180克"
    claim_3_unconfirmed = "医疗级除菌999"

    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        r_intent = await client.post(
            "/api/v1/studio/intents",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="b8-item10-e2e-happy"),
            json={
                "intent_kind": "idea_text",
                "idea_text": f"{claim_1}；{claim_2}；{claim_3_unconfirmed}",
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
                "fast_mode": False,
            },
        )
        assert r_intent.status_code == 201, r_intent.text
        body = r_intent.json()
        product_id = body["product_id"]
        project_id = UUID(body["project_id"])

        r_prod = await client.get(f"/api/v1/studio/products/{product_id}", cookies=cookies)
        assert r_prod.status_code == 200
        facts = r_prod.json()["facts"]
        assert len(facts) == 3
        confirmed_ids: list[str] = []
        for f in facts:
            if f["claim"] in {claim_1, claim_2}:
                r_ok = await client.patch(
                    f"/api/v1/products/{product_id}/facts/{f['id']}",
                    cookies=cookies,
                    headers=_csrf_headers(csrf),
                    json={"status": "confirmed"},
                )
                assert r_ok.status_code == 200
                confirmed_ids.append(f["id"])

    # Clear sell_price_card_version ONLY to bypass out-of-scope B4 text=0 COST_CAP_EXCEEDED bug (COST_CAP 修复后移除).
    await db_session.execute(
        update(VideoProjectRecord)
        .where(VideoProjectRecord.id == project_id)
        .values(sell_price_card_version=None)
    )
    await db_session.commit()

    project = await VideoProjectRepository(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    ).get(project_id)
    assert project is not None

    res = await _run_scripts_tts_assemble_and_collect_leaks(
        db_session=db_session,
        monkeypatch=monkeypatch,
        tmp_path=tmp_path,
        project=project,
        echoed_claims=[claim_1, claim_2],
        forbidden_claims=[claim_3_unconfirmed],
        supported_fact_ids=confirmed_ids,
    )
    assert res["blocked_at_step"] is None, f"Confirmed happy path was wrongly blocked: {res}"
    # Prompt handed to LLM must contain ONLY the 2 confirmed claims in selling_points
    captured_prompt = "\n".join(res["scripts_prompt_captured"])
    assert claim_1 in captured_prompt and claim_2 in captured_prompt
    assert f'"selling_points": ["{claim_1}", "{claim_2}"]' in captured_prompt or (
        claim_3_unconfirmed not in captured_prompt.split("Allowed confirmed/locked facts")[0]
    )
    assert any(claim_1 in t and claim_2 in t for t in res["tts_texts"])
    assert res["tts_contains_forbidden"] == []
    joined_subs = "\n".join(res["subtitle_texts"])
    assert claim_1 in joined_subs and claim_2 in joined_subs
    assert res["subtitle_contains_forbidden"] == []
