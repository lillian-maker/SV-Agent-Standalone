"""Integration tests for PR #50 review fixes (W6-I3):

1. Shots created in an en-US project without explicit ``locale`` (via storyboard expand,
   ``VideoShotService.create_shot``, or HTTP ``POST /api/v1/video-projects/{id}/shots``) must
   inherit the project's ``source_locale``/``language`` (``en-US``) instead of defaulting to
   ``zh-CN`` and getting blocked by ``TALENT_LICENSE_NOT_FOUND``. Explicitly setting
   ``locale="zh-CN"`` in an ``en-US`` project remains a foreign-dubbing B9 shot.
2. Full shot TTS execution with ``REM_ENGLISH_TTS_PROVIDER=tencent_cloud_tts`` (``MockTransport``,
   zero egress) and default ``fake`` must reserve and settle cleanly through
   ``DbVideoProjectStepJournal`` without raising ``PriceCardModelUnpriced``, with exact
   character-based cost receipts for both LLM (``501009``) and premium (``101050``) voices.
"""

from __future__ import annotations

import base64
import json
import os
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.adapters.db.points_ledger_models import PointsLedgerEntryRecord
from app.adapters.db.tenant_guard import tenant_scope
from app.adapters.db.tenant_models import TenantRecord
from app.adapters.db.video_project_models import VideoProjectSubmitAttemptRecord
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.providers.b9_factory import build_english_tts_provider
from app.adapters.providers.tencent_cloud_tts import FakeEnglishTtsProvider
from app.application.video_project_journal import DbVideoProjectStepJournal
from app.application.video_shot_executor import VideoShotExecutor
from app.application.video_shots import ShotCreateInput, VideoShotService
from app.domain.video.budget import BudgetLimits
from app.domain.video.projects import FactBindingMode, VideoProject
from app.domain.video.scenes import SceneKey
from app.ports.media_intake import MediaProbeResult
from app.settings import Settings, settings


def _db_url() -> str:
    return os.environ.get(
        "TEST_DATABASE_URL",
        "postgresql+asyncpg://postgres:postgres@127.0.0.1:19543/rem_test_w6_i3",
    )


class _StubProbe:
    async def probe(self, _media) -> MediaProbeResult:
        return MediaProbeResult(
            duration_seconds=2.5,
            width=None,
            height=None,
            video_codec=None,
            has_audio=True,
        )

    async def probe_audio(self, _media) -> MediaProbeResult:
        return MediaProbeResult(
            duration_seconds=2.5,
            width=None,
            height=None,
            video_codec=None,
            has_audio=True,
        )


async def _seed_tenant_with_credits(factory, *, credits: int = 5000) -> UUID:
    tid = uuid4()
    now = datetime.now(UTC)
    async with factory() as s, s.begin():
        s.add(
            TenantRecord(
                id=tid,
                kind="personal",
                name="W6-I3 Review",
                billing_account_id=uuid4(),
                status="active",
                created_at=now,
                updated_at=now,
            )
        )
    async with factory() as s, s.begin():
        await s.execute(
            text(
                "INSERT INTO tenant_points_accounts (tenant_id, synthetic_credit_limit, updated_at) "
                "VALUES (:tid, :amt, :now) "
                "ON CONFLICT (tenant_id) DO UPDATE SET synthetic_credit_limit = :amt"
            ),
            {"tid": tid, "amt": credits, "now": now},
        )
    return tid


async def _create_en_project(factory, tid: UUID, *, source_locale: str | None = None) -> VideoProject:
    brief: dict = {
        "prompt": "Momcozy KleanPal Pro countertop bottle washer demo",
        "product_name": "KleanPal Pro",
        "selling_points": ["Rapid Wash in 19 minutes"],
        "usage_scene": "Kitchen counter",
        "tone": "Warm",
        "language": "en-US",
        "target_region": "US",
        "aspect_ratio": "9:16",
        "duration_seconds": 15,
    }
    if source_locale is not None:
        brief["source_locale"] = source_locale
    proj = VideoProject.create(
        scene=SceneKey.FAST_MODE,
        title="EN Native Shot Locale Review",
        brief=brief,
        now=datetime.now(UTC),
        fact_binding_mode=FactBindingMode.EXEMPT,
        target_duration_seconds=15,
    )
    with tenant_scope(tid):
        async with factory() as s, s.begin():
            await VideoProjectRepository(s, tenant_id=tid).add(proj)
    return proj


def _make_executor(
    factory,
    tid: UUID,
    tmp_path: Path,
    *,
    english_tts_provider,
    default_english_voice_id: str = "501009",
) -> VideoShotExecutor:
    return VideoShotExecutor(
        session_factory=factory,
        video_provider=object(),  # type: ignore[arg-type]
        tts_provider=object(),  # type: ignore[arg-type]
        english_tts_provider=english_tts_provider,
        default_voice_id="5mZxJZhSmJTjL7GoYfYI",
        default_english_voice_id=default_english_voice_id,
        intake=object(),  # type: ignore[arg-type]
        probe=_StubProbe(),  # type: ignore[arg-type]
        assembler=object(),  # type: ignore[arg-type]
        journal=DbVideoProjectStepJournal(factory, tenant_id=tid),
        output_root=tmp_path,
        tenant_id=tid,
    )


async def test_en_project_expand_and_create_shot_without_locale_use_native_en_fake_tts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "paid_calls_enabled", True)
    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        tid = await _seed_tenant_with_credits(factory)
        proj_expand = await _create_en_project(factory, tid)
        proj_create = await _create_en_project(factory, tid)

        # 1. Storyboard / step expand without locale field
        with tenant_scope(tid):
            async with factory() as s, s.begin():
                svc = VideoShotService(s, tenant_id=tid)
                expanded = await svc.expand_shots_from_step_output(
                    proj_expand.id,
                    [
                        {
                            "visual": "Kitchen sink full of baby bottles",
                            "voiceover": "Tired of scrubbing bottles every night?",
                            "on_screen_text": "Tired of scrubbing bottles?",
                            "duration_seconds": 5,
                        },
                        {
                            "visual": "KleanPal Pro hero shot",
                            "voiceover": "Rapid Wash in 19 minutes.",
                            "on_screen_text": "Rapid Wash in 19 min",
                            "duration_seconds": 10,
                        },
                    ],
                    target_duration_seconds=15,
                )
            assert [sh.locale for sh in expanded] == ["en-US", "en-US"]

            # Dispatch shot 1 and run preflight + full TTS with fake English TTS
            async with factory() as s, s.begin():
                svc = VideoShotService(s, tenant_id=tid)
                dispatched_exp = await svc.dispatch_shot_generation(
                    proj_expand.id, expanded[0].id
                )
            version_exp = dispatched_exp.version
            assert version_exp.locale == "en-US"

            fake_en = FakeEnglishTtsProvider()
            executor = _make_executor(factory, tid, tmp_path, english_tts_provider=fake_en)
            await executor._run_zero_cost_preflight(
                project=proj_expand,
                shot=expanded[0],
                version=version_exp,
                needs_video=False,
                needs_tts=True,
                tenant_id=tid,
            )
            shot_dir = tmp_path / "exp_shot"
            shot_dir.mkdir(parents=True, exist_ok=True)
            tts_out = await executor._execute_shot_tts(
                project=proj_expand,
                shot=expanded[0],
                version=version_exp,
                limits=BudgetLimits(max_credits=5000),
                shot_dir=shot_dir,
                tenant_id=tid,
            )
            assert tts_out["provider"] == "fake-english-tts"
            assert tts_out["tts_provider_mode"] == "fake"
            assert len(fake_en.calls) == 1
            assert fake_en.calls[0].model == "fake-english-tts-v1"
            assert tts_out["credits_settled"] >= 1

        # 2. VideoShotService.create_shot without locale inherits en-US; explicit zh-CN is still B9-blocked
        with tenant_scope(tid):
            async with factory() as s, s.begin():
                svc = VideoShotService(s, tenant_id=tid)
                created = await svc.create_shot(
                    proj_create.id,
                    ShotCreateInput(
                        visual_prompt="Mom holding baby",
                        voiceover_text="Busy mornings stay calm.",
                        duration_seconds=5,
                    ),
                )
            assert created.locale == "en-US"

            async with factory() as s, s.begin():
                svc = VideoShotService(s, tenant_id=tid)
                with pytest.raises(Exception) as exc_info:
                    await svc.create_shot(
                        proj_create.id,
                        ShotCreateInput(
                            visual_prompt="Explicit zh-CN dub on en-US project",
                            voiceover_text="每天都很轻松",
                            duration_seconds=5,
                            locale="zh-CN",
                            target_region="CN",
                        ),
                    )
                assert getattr(exc_info.value, "code", None) == "TALENT_LICENSE_NOT_FOUND"
    finally:
        await engine.dispose()


async def test_http_create_shot_omitting_locale_inherits_project_en_us(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.api.auth import WEB_SESSION_COOKIE_NAME
    from tests.integration.video.test_w4_fix2_ai_disclosure import (
        HTTPS_ORIGIN,
        _csrf,
        _seed_and_login_tenant,
        _setup_committed_app,
    )

    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    try:
        tid, _bid, _sub, sid, csrf = await _seed_and_login_tenant(
            app, factory, provider, label="w6i3http"
        )
        proj = await _create_en_project(factory, tid)
        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
            resp = await client.post(
                f"/api/v1/video-projects/{proj.id}/shots",
                headers=_csrf(csrf),
                json={
                    "visual_prompt": "Clean countertop bottle washer",
                    "voiceover_text": "Rapid Wash in 19 minutes.",
                    "duration_seconds": 5,
                },
            )
            assert resp.status_code == 201, resp.text
            assert resp.json()["locale"] == "en-US"

            resp_zh = await client.post(
                f"/api/v1/video-projects/{proj.id}/shots",
                headers=_csrf(csrf),
                json={
                    "visual_prompt": "Explicit zh-CN dubbing",
                    "voiceover_text": "温和舒适",
                    "duration_seconds": 5,
                    "locale": "zh-CN",
                    "target_region": "CN",
                },
            )
            assert resp_zh.status_code == 422, resp_zh.text
            assert resp_zh.json()["code"] == "TALENT_LICENSE_NOT_FOUND"
    finally:
        await engine.dispose()


@pytest.mark.parametrize(
    ("voice_id", "expected_model", "expected_unit_price"),
    [
        ("501009", "tencent-tts-llm-v1", Decimal("0.120000")),
        ("101050", "tencent-tts-premium-v1", Decimal("0.030000")),
    ],
)
async def test_tencent_cloud_tts_shot_execution_reserves_and_settles_without_unpriced_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    voice_id: str,
    expected_model: str,
    expected_unit_price: Decimal,
) -> None:
    monkeypatch.setattr(settings, "paid_calls_enabled", True)
    audio_b64 = base64.b64encode(b"ID3FAKE_MOCKED_TENCENT_TTS").decode("ascii")
    captured_requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append(request)
        return httpx.Response(
            200,
            json={"Response": {"Audio": audio_b64, "SessionId": "s1", "RequestId": "r1"}},
        )

    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        tid = await _seed_tenant_with_credits(factory)
        proj = await _create_en_project(factory, tid)
        voiceover_text = "Rapid Wash in as little as 19 minutes."
        with tenant_scope(tid):
            async with factory() as s, s.begin():
                svc = VideoShotService(s, tenant_id=tid)
                shots = await svc.expand_shots_from_step_output(
                    proj.id,
                    [
                        {
                            "visual": "Hero bottle washer shot",
                            "voiceover": voiceover_text,
                            "duration_seconds": 5,
                            "locale": "en-US",
                        }
                    ],
                    target_duration_seconds=15,
                )
                dispatched = await svc.dispatch_shot_generation(proj.id, shots[0].id)
                version = dispatched.version

            cfg = Settings(
                _env_file=None,
                english_tts_provider="tencent_cloud_tts",
                tencent_cloud_tts_voice_id=voice_id,
            )
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                tts_adapter = build_english_tts_provider(
                    cfg,
                    client=client,
                    secret="AKID_FAKE:KEY_FAKE",
                )
                executor = _make_executor(
                    factory,
                    tid,
                    tmp_path,
                    english_tts_provider=tts_adapter,
                    default_english_voice_id=voice_id,
                )
                shot_dir = tmp_path / f"tts_{voice_id}"
                shot_dir.mkdir(parents=True, exist_ok=True)
                out = await executor._execute_shot_tts(
                    project=proj,
                    shot=shots[0],
                    version=version,
                    limits=BudgetLimits(max_credits=5000),
                    shot_dir=shot_dir,
                    tenant_id=tid,
                )

            assert len(captured_requests) == 1
            body = json.loads(captured_requests[0].content.decode("utf-8"))
            assert body["VoiceType"] == int(voice_id)
            assert out["provider"] == "tencent_cloud_tts"
            assert out["tts_provider_mode"] == "live"
            assert out["model"] == expected_model

            expected_cost = (
                Decimal(len(voiceover_text)) / Decimal(1000) * expected_unit_price
            ).quantize(Decimal("0.000001"))
            assert Decimal(str(out["estimated_cost_cny"])) == expected_cost

            async with factory() as s:
                attempts = list(
                    await s.scalars(
                        select(VideoProjectSubmitAttemptRecord).where(
                            VideoProjectSubmitAttemptRecord.project_id == proj.id,
                            VideoProjectSubmitAttemptRecord.operation == "tts",
                        )
                    )
                )
                assert len(attempts) == 1
                assert attempts[0].model == expected_model
                assert attempts[0].status == "reconciled_charged"

                ledger = list(
                    await s.scalars(
                        select(PointsLedgerEntryRecord).where(
                            PointsLedgerEntryRecord.project_id == proj.id,
                            PointsLedgerEntryRecord.attempt_id == attempts[0].id,
                        )
                    )
                )
                assert len(ledger) >= 2  # reserve + settle
                assert {e.entry_type for e in ledger} >= {"reserve", "settle"}
    finally:
        await engine.dispose()
