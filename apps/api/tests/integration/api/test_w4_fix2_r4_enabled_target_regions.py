"""TDD tests for W4-FIX2 R4: REM_AVATAR_DUBBING_ENABLED_TARGET_REGIONS allowlist (default CN,US)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text

from app.adapters.db.points_ledger_models import PointsLedgerEntryRecord
from app.adapters.db.tenant_guard import tenant_scope
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.db.video_shot_repository import VideoShotRepository
from app.adapters.providers.fake_avatar import FakeAvatarProvider
from app.adapters.providers.fake_dubbing_tts import FakeDubbingTtsProvider
from app.application.talent_rights import upsert_platform_talent_asset
from app.application.video_project_journal import DbVideoProjectStepJournal
from app.application.video_shot_executor import VideoShotExecutor
from app.domain.identity.web_session import WEB_SESSION_COOKIE_NAME
from app.domain.sage_contracts.error_codes import ERROR_CODE_MAPPINGS
from app.domain.video.budget import BudgetLimits
from app.domain.video.contracts import VideoTaskState
from app.domain.video.projects import (
    FactBindingMode,
    VideoProject,
    VideoProjectStatus,
    VideoStepStatus,
)
from app.domain.video.scenes import SceneKey, StepKey
from app.domain.video.shots import ShotKind, ShotStatus, TransitionType, VideoShot, VideoShotVersion
from app.ports.media_assembly import MediaAssemblyResult
from app.ports.media_intake import DownloadedMedia, MediaProbeResult
from app.ports.video_provider import VideoSubmission, VideoTaskStatus
from app.settings import settings
from tests.integration.api.test_studio_b3_features import (
    HTTPS_ORIGIN,
    _csrf,
    _seed_and_login_tenant,
    _setup_committed_app,
)


class _DummyVideoProvider:
    provider_label = "fake-video"

    async def submit(self, req) -> VideoSubmission:
        return VideoSubmission(
            provider="fake-video", model=req.model, task_id=f"tv-{uuid4().hex[:8]}", state=VideoTaskState.RUNNING
        )

    async def get_status(self, sub: VideoSubmission) -> VideoTaskStatus:
        return VideoTaskStatus(task_id=sub.task_id, state=VideoTaskState.SUCCEEDED, output_url="https://example.invalid/c.mp4")


class _DummyIntake:
    async def download(self, _url: str, destination_dir: Path) -> DownloadedMedia:
        destination_dir.mkdir(parents=True, exist_ok=True)
        p = destination_dir / "dl.mp4"
        p.write_bytes(b"fake")
        return DownloadedMedia(path=p, sha256="a" * 64, size_bytes=4, mime_type="video/mp4")


class _DummyProbe:
    async def probe(self, _media: DownloadedMedia) -> MediaProbeResult:
        return MediaProbeResult(duration_seconds=5.0, width=720, height=1280, video_codec="h264", has_audio=True)

    async def probe_audio(self, _media: DownloadedMedia) -> MediaProbeResult:
        return MediaProbeResult(duration_seconds=5.0, width=None, height=None, video_codec=None, has_audio=True)


class _DummyAssembler:
    async def compose(self, req) -> MediaAssemblyResult:
        req.output_path.parent.mkdir(parents=True, exist_ok=True)
        req.output_path.write_bytes(b"fake")
        return MediaAssemblyResult(
            path=req.output_path, sha256="b" * 64, size_bytes=4, duration_seconds=15.0,
            width=req.width, height=req.height, video_codec="h264", has_audio=True,
        )


def test_r4_error_code_and_config_default() -> None:
    assert settings.parsed_avatar_dubbing_enabled_target_regions() == ("CN", "US")
    mapping = ERROR_CODE_MAPPINGS.get("TARGET_REGION_NOT_ENABLED")
    assert mapping is not None
    assert mapping.default_http_status == 422
    assert mapping.seller_message == "该地区暂未开放数字人与多语言投放。"


async def test_r4_b9_paths_reject_jp_and_global_with_zero_ledger_and_allow_cn_us(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    monkeypatch.setattr(settings, "studio_feature_avatar_dubbing", True)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    monkeypatch.setattr(settings, "paid_calls_enabled", True)
    try:
        tid, _bid, _sub, sid, csrf = await _seed_and_login_tenant(
            app, factory, provider, label="w4f2r4"
        )
        now = datetime.now(UTC)
        sfx = uuid4().hex[:6]
        async with factory() as s, s.begin():
            await s.execute(
                text(
                    "INSERT INTO tenant_points_accounts (tenant_id, synthetic_credit_limit, updated_at) "
                    "VALUES (:tid, 100000, :now) "
                    "ON CONFLICT (tenant_id) DO UPDATE SET synthetic_credit_limit = 100000"
                ),
                {"tid": tid, "now": now},
            )
            av = await upsert_platform_talent_asset(
                s,
                asset_code=f"w4f2-r4-av-{sfx}",
                subject_type="avatar_likeness",
                source_kind="platform_stock_licensed",
                provider_catalog_ref=f"fake-r4-av-{sfx}",
                display_label="R4 Avatar",
                supported_locales=["zh-CN", "en-US"],
                allowed_shot_kinds=["avatar_talking_head", "product_holding_live"],
                allowed_regions=["CN", "US", "JP", "GLOBAL"],
                rights_status="authorized",
                review_status="approved",
                actor_age_verified_adult=True,
                actor_id="ops",
            )
            vc = await upsert_platform_talent_asset(
                s,
                asset_code=f"w4f2-r4-vc-{sfx}",
                subject_type="voice",
                source_kind="platform_stock_licensed",
                provider_catalog_ref=f"fake-r4-vc-{sfx}",
                display_label="R4 Voice",
                supported_locales=["zh-CN", "en-US"],
                allowed_shot_kinds=["standard_gen", "avatar_talking_head", "product_holding_live"],
                allowed_regions=["CN", "US", "JP", "GLOBAL"],
                rights_status="authorized",
                review_status="approved",
                actor_age_verified_adult=True,
                actor_id="ops",
            )
        av_id, vc_id = av.id, vc.id

        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
            r_p = await client.post(
                "/api/v1/studio/video-projects",
                headers=_csrf(csrf, idem=f"p-{uuid4().hex}"),
                json={
                    "title": "R4 Region Gate Project",
                    "target_duration_seconds": 15,
                    "aspect_ratio": "9:16",
                    "fast_mode": True,
                },
            )
            assert r_p.status_code == 201, r_p.text
            pid = UUID(r_p.json()["id"])

            # 1. Create shot: JP and GLOBAL rejected with 422 TARGET_REGION_NOT_ENABLED
            for bad_region in ("JP", "GLOBAL"):
                r_bad = await client.post(
                    f"/api/v1/video-projects/{pid}/shots",
                    headers=_csrf(csrf),
                    json={
                        "visual_prompt": "Avatar shot",
                        "duration_seconds": 5,
                        "shot_kind": "avatar_talking_head",
                        "avatar_asset_id": str(av_id),
                        "avatar_owner_scope": "platform",
                        "locale": "en-US",
                        "target_region": bad_region,
                    },
                )
                assert r_bad.status_code == 422, r_bad.text
                assert r_bad.json()["code"] == "TARGET_REGION_NOT_ENABLED"

            # CN and US allowed
            r_cn = await client.post(
                f"/api/v1/video-projects/{pid}/shots",
                headers=_csrf(csrf),
                json={
                    "visual_prompt": "CN avatar",
                    "duration_seconds": 5,
                    "shot_kind": "avatar_talking_head",
                    "avatar_asset_id": str(av_id),
                    "avatar_owner_scope": "platform",
                    "voice_asset_id": str(vc_id),
                    "voice_owner_scope": "platform",
                    "locale": "zh-CN",
                    "target_region": "CN",
                },
            )
            assert r_cn.status_code == 201, r_cn.text
            r_us = await client.post(
                f"/api/v1/video-projects/{pid}/shots",
                headers=_csrf(csrf),
                json={
                    "visual_prompt": "US avatar",
                    "duration_seconds": 5,
                    "shot_kind": "avatar_talking_head",
                    "avatar_asset_id": str(av_id),
                    "avatar_owner_scope": "platform",
                    "voice_asset_id": str(vc_id),
                    "voice_owner_scope": "platform",
                    "locale": "en-US",
                    "target_region": "US",
                },
            )
            assert r_us.status_code == 201, r_us.text
            us_sid = r_us.json()["id"]

            # 2. Update shot: JP and GLOBAL rejected; US allowed
            for bad_region in ("JP", "GLOBAL"):
                r_upd_bad = await client.patch(
                    f"/api/v1/video-projects/{pid}/shots/{us_sid}",
                    headers=_csrf(csrf),
                    json={"target_region": bad_region},
                )
                assert r_upd_bad.status_code == 422, r_upd_bad.text
                assert r_upd_bad.json()["code"] == "TARGET_REGION_NOT_ENABLED"

            r_upd_ok = await client.patch(
                f"/api/v1/video-projects/{pid}/shots/{us_sid}",
                headers=_csrf(csrf),
                json={"target_region": "US"},
            )
            assert r_upd_ok.status_code == 200, r_upd_ok.text

            # 3. derive-locales (dry_run and live): JP and GLOBAL rejected; US allowed
            for dry in (True, False):
                for bad_region in ("JP", "GLOBAL"):
                    hdrs = _csrf(csrf) if dry else _csrf(csrf, idem=f"dl-{uuid4().hex}")
                    r_dl_bad = await client.post(
                        f"/api/v1/studio/video-projects/{pid}/derive-locales",
                        headers=hdrs,
                        json={
                            "target_locale": "en-US",
                            "target_region": bad_region,
                            "derivation_mode": "dub_only",
                            "voice_asset_id": str(vc_id),
                            "voice_owner_scope": "platform",
                            "dry_run": dry,
                        },
                    )
                    assert r_dl_bad.status_code == 422, r_dl_bad.text
                    assert r_dl_bad.json()["code"] == "TARGET_REGION_NOT_ENABLED"

            r_dl_dry_ok = await client.post(
                f"/api/v1/studio/video-projects/{pid}/derive-locales",
                headers=_csrf(csrf),
                json={
                    "target_locale": "en-US",
                    "target_region": "US",
                    "derivation_mode": "dub_only",
                    "voice_asset_id": str(vc_id),
                    "voice_owner_scope": "platform",
                    "dry_run": True,
                },
            )
            assert r_dl_dry_ok.status_code == 200, r_dl_dry_ok.text

            # 4. Pre-existing JP avatar shot in DB (e.g. legacy test data):
            # - Detail echo STILL works (200)
            # - PUT ai-disclosure rejected (422)
            # - generate & generate-all rejected (422) with 0 ledger entries
            # - worker execute_shot_version blocks with TARGET_REGION_NOT_ENABLED and 0 ledger entries
            jp_proj = VideoProject.create(
                scene=SceneKey.FAST_MODE,
                title="Legacy JP Project",
                brief={"prompt": "jp", "aspect_ratio": "9:16", "duration_seconds": 15, "language": "en-US", "target_region": "JP"},
                now=now,
                fact_binding_mode=FactBindingMode.EXEMPT,
                target_duration_seconds=15,
                sell_price_card_version="sell-provisional-v3",
            )
            jp_proj = jp_proj.__class__(
                **{
                    **{f: getattr(jp_proj, f) for f in jp_proj.__dataclass_fields__},
                    "status": VideoProjectStatus.RUNNING,
                    "steps": tuple(
                        st.__class__(
                            key=st.key, label=st.label, gate_after=st.gate_after,
                            status=VideoStepStatus.COMPLETED if st.key is StepKey.SCRIPTS else VideoStepStatus.PENDING,
                            output={"ok": True} if st.key is StepKey.SCRIPTS else None,
                            error_code=None, error_message=None, started_at=now, finished_at=now,
                        )
                        for st in jp_proj.steps
                    ),
                }
            )
            jp_sid = uuid4()
            jp_vid = uuid4()
            with tenant_scope(tid):
                async with factory() as s, s.begin():
                    await VideoProjectRepository(s, tenant_id=tid).add(jp_proj)
                    s_repo = VideoShotRepository(s, tenant_id=tid)
                    await s_repo.add_shot(
                        VideoShot(
                            id=jp_sid, project_id=jp_proj.id, position=1,
                            visual_prompt="JP avatar", voiceover_text="Hello", caption_text="Hello",
                            duration_seconds=15, transition_type=TransitionType.NONE,
                            transition_duration_seconds=0.0, bound_fact_ids=(),
                            status=ShotStatus.PENDING, current_version_id=None, current_version_number=0,
                            invalidated_downstream=False, created_at=now, updated_at=now,
                            shot_kind=ShotKind.AVATAR_TALKING_HEAD,
                            avatar_asset_id=av_id, avatar_owner_scope="platform",
                            voice_asset_id=vc_id, voice_owner_scope="platform",
                            locale="en-US", target_region="JP", lip_sync_enabled=True,
                        )
                    )

            # Detail echo unaffected!
            r_det = await client.get(f"/api/v1/studio/video-projects/{jp_proj.id}")
            assert r_det.status_code == 200, r_det.text

            # PUT ai-disclosure blocked
            r_disc = await client.put(
                f"/api/v1/studio/video-projects/{jp_proj.id}/ai-disclosure",
                headers=_csrf(csrf),
                json={"visible_badge": False, "acknowledge_disclosure_responsibility": True},
            )
            assert r_disc.status_code == 422, r_disc.text
            assert r_disc.json()["code"] == "TARGET_REGION_NOT_ENABLED"

            # generate & generate-all blocked with 0 ledger entries
            r_gen = await client.post(
                f"/api/v1/video-projects/{jp_proj.id}/shots/{jp_sid}/generate",
                headers=_csrf(csrf, idem=f"gen-{uuid4().hex}"),
            )
            assert r_gen.status_code == 422, r_gen.text
            assert r_gen.json()["code"] == "TARGET_REGION_NOT_ENABLED"

            r_all = await client.post(
                f"/api/v1/video-projects/{jp_proj.id}/shots/generate-all",
                headers=_csrf(csrf, idem=f"all-{uuid4().hex}"),
            )
            assert r_all.status_code == 422, r_all.text
            assert r_all.json()["code"] == "TARGET_REGION_NOT_ENABLED"

            # Seed an active pending version to simulate a legacy queued JP shot hitting worker preflight
            with tenant_scope(tid):
                async with factory() as s, s.begin():
                    s_repo = VideoShotRepository(s, tenant_id=tid)
                    await s_repo.create_shot_version(
                        VideoShotVersion(
                            id=jp_vid, shot_id=jp_sid, project_id=jp_proj.id, version_number=1,
                            status=ShotStatus.PENDING, prompt_snapshot="JP avatar",
                            voiceover_snapshot="Hello", caption_snapshot="Hello",
                            duration_seconds=15, requested_provider_duration_seconds=15,
                            bound_fact_ids_snapshot=(), model="fake-avatar-v1", resolution="720p",
                            aspect_ratio="9:16", seed=None, consistency_mode="text_only",
                            degraded_fields=(), input_digest="9" * 64,
                            idempotency_key=f"jp-{uuid4().hex}", keyframe_storage_path=None,
                            keyframe_sha256=None, clip_storage_path=None, clip_sha256=None,
                            clip_duration_seconds=None, tts_storage_path=None, tts_sha256=None,
                            tts_duration_seconds=None, credits_reserved=0, credits_settled=0,
                            credits_released=0, error_code=None, error_detail=None,
                            regenerate_reason=None, created_at=now, updated_at=now,
                            shot_kind=ShotKind.AVATAR_TALKING_HEAD,
                            avatar_asset_id=av_id, avatar_owner_scope="platform",
                            voice_asset_id=vc_id, voice_owner_scope="platform",
                            locale="en-US", target_region="JP", lip_sync_enabled=True,
                        )
                    )
                    await s_repo.update_shot(
                        jp_proj.id, jp_sid, values={"current_version_id": jp_vid, "current_version_number": 1}
                    )

        # Worker preflight blocks with TARGET_REGION_NOT_ENABLED and 0 ledger entries
        with tenant_scope(tid):
            executor = VideoShotExecutor(
                session_factory=factory,
                video_provider=_DummyVideoProvider(),  # type: ignore[arg-type]
                tts_provider=FakeDubbingTtsProvider(),  # type: ignore[arg-type]
                dubbing_tts_provider=FakeDubbingTtsProvider(),  # type: ignore[arg-type]
                avatar_provider=FakeAvatarProvider(),  # type: ignore[arg-type]
                default_voice_id="voice-warm-zh-1",
                intake=_DummyIntake(),  # type: ignore[arg-type]
                probe=_DummyProbe(),  # type: ignore[arg-type]
                assembler=_DummyAssembler(),  # type: ignore[arg-type]
                journal=DbVideoProjectStepJournal(factory, tenant_id=tid),
                output_root=tmp_path,
                budget_limits=BudgetLimits(max_video_seconds=120, max_paid_submits=30, max_credits=10000),
                requeue_on_poll_pending=False,
                tenant_id=tid,
            )
            res = await executor.execute_shot_version(jp_proj.id, jp_vid, tenant_id=tid)
            assert res.status is ShotStatus.FAILED
            assert res.error_code == "TARGET_REGION_NOT_ENABLED"

        async with factory() as s:
            entries = list(
                await s.scalars(
                    select(PointsLedgerEntryRecord).where(
                        PointsLedgerEntryRecord.tenant_id == tid,
                        PointsLedgerEntryRecord.project_id == jp_proj.id,
                    )
                )
            )
            assert entries == []
    finally:
        await engine.dispose()
