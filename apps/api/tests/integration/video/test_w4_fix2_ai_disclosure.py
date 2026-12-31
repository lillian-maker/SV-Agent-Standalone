"""TDD integration tests for W4-FIX2 item 2: AI disclosure policy & compliance."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text

from app.adapters.db.avatar_dubbing_models import TalentLicenseAuditEventRecord
from app.adapters.db.tenant_guard import tenant_scope
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.db.video_shot_repository import VideoShotRepository
from app.application.delivery_envelopes import DeliveryEnvelopeService
from app.application.talent_rights import upsert_platform_talent_asset
from app.application.video_project_journal import DbVideoProjectStepJournal
from app.application.video_project_reviews import VideoProjectReviewService
from app.application.video_shot_executor import StepBlocked, VideoShotExecutor
from app.domain.identity.web_session import WEB_SESSION_COOKIE_NAME
from app.domain.video.projects import FactBindingMode, VideoProject, VideoStepStatus
from app.domain.video.scenes import SceneKey, StepKey
from app.domain.video.shots import ShotKind, ShotStatus, TransitionType, VideoShot, VideoShotVersion
from app.ports.media_assembly import MediaAssemblyRequest, MediaAssemblyResult
from app.settings import settings
from tests.integration.api.test_studio_b3_features import (
    HTTPS_ORIGIN,
    _csrf,
    _seed_and_login_tenant,
    _setup_committed_app,
)


class _RecordingAssembler:
    def __init__(self) -> None:
        self.requests: list[MediaAssemblyRequest] = []

    async def compose(self, request: MediaAssemblyRequest) -> MediaAssemblyResult:
        self.requests.append(request)
        request.output_path.parent.mkdir(parents=True, exist_ok=True)
        payload = b"fake-assembled-mp4"
        request.output_path.write_bytes(payload)
        import hashlib

        return MediaAssemblyResult(
            path=request.output_path,
            sha256=hashlib.sha256(payload).hexdigest(),
            size_bytes=len(payload),
            duration_seconds=float(sum(request.clip_durations) or 15.0),
            width=request.width,
            height=request.height,
            video_codec="h264",
            has_audio=True,
        )


async def _seed_talent(factory) -> tuple[UUID, UUID]:
    sfx = uuid4().hex[:6]
    async with factory() as s, s.begin():
        av = await upsert_platform_talent_asset(
            s,
            asset_code=f"w4f2-aid-av-{sfx}",
            subject_type="avatar_likeness",
            source_kind="platform_stock_licensed",
            provider_catalog_ref=f"fake-aid-av-{sfx}",
            display_label="Disclosure Host",
            supported_locales=["zh-CN", "en-US"],
            allowed_shot_kinds=["avatar_talking_head", "product_holding_live"],
            allowed_regions=["CN", "US"],
            rights_status="authorized",
            review_status="approved",
            actor_age_verified_adult=True,
            actor_id="ops",
        )
        vc = await upsert_platform_talent_asset(
            s,
            asset_code=f"w4f2-aid-vc-{sfx}",
            subject_type="voice",
            source_kind="platform_stock_licensed",
            provider_catalog_ref=f"fake-aid-vc-{sfx}",
            display_label="Disclosure Voice",
            supported_locales=["zh-CN", "en-US"],
            allowed_shot_kinds=["standard_gen", "avatar_talking_head", "product_holding_live"],
            allowed_regions=["CN", "US"],
            rights_status="authorized",
            review_status="approved",
            actor_age_verified_adult=True,
            actor_id="ops",
        )
    return av.id, vc.id


async def _seed_project_with_shots(
    factory,
    tenant_id: UUID,
    output_root: Path,
    *,
    shot_specs: list[dict[str, Any]],
    language: str = "zh-CN",
) -> UUID:
    now = datetime.now(UTC)
    proj = VideoProject.create(
        scene=SceneKey.FAST_MODE,
        title="AI Disclosure Test",
        brief={
            "prompt": "AI disclosure test",
            "aspect_ratio": "9:16",
            "duration_seconds": 15,
            "language": language,
        },
        now=now,
        fact_binding_mode=FactBindingMode.EXEMPT,
        target_duration_seconds=15,
        sell_price_card_version="sell-provisional-v3",
    )
    proj_dir = output_root / "tenants" / str(tenant_id) / str(proj.id) / "clips"
    proj_dir.mkdir(parents=True, exist_ok=True)
    async with factory() as s, s.begin():
        await s.execute(
            text(
                "INSERT INTO tenant_points_accounts "
                "(tenant_id, synthetic_credit_limit, updated_at) "
                "VALUES (:tid, 50000, :now) "
                "ON CONFLICT (tenant_id) DO UPDATE SET synthetic_credit_limit = 50000"
            ),
            {"tid": tenant_id, "now": now},
        )
        with tenant_scope(tenant_id):
            await VideoProjectRepository(s, tenant_id=tenant_id).add(proj)
            s_repo = VideoShotRepository(s, tenant_id=tenant_id)
            for idx, spec in enumerate(shot_specs, start=1):
                clip_file = proj_dir / f"shot-{idx}.mp4"
                clip_file.write_bytes(b"fake-clip")
                rel_clip = str(clip_file.relative_to(output_root))
                sid = uuid4()
                vid = uuid4()
                shot = VideoShot(
                    id=sid,
                    project_id=proj.id,
                    position=idx,
                    visual_prompt=f"Shot {idx}",
                    voiceover_text="",
                    caption_text="",
                    duration_seconds=int(spec.get("duration_seconds", 15)),
                    transition_type=TransitionType.NONE,
                    transition_duration_seconds=0.0,
                    bound_fact_ids=(),
                    status=ShotStatus.SUCCEEDED,
                    current_version_id=None,
                    current_version_number=0,
                    invalidated_downstream=False,
                    created_at=now,
                    updated_at=now,
                    shot_kind=ShotKind(spec.get("shot_kind", "standard_gen")),
                    avatar_asset_id=spec.get("avatar_asset_id"),
                    avatar_owner_scope=spec.get("avatar_owner_scope"),
                    voice_asset_id=spec.get("voice_asset_id"),
                    voice_owner_scope=spec.get("voice_owner_scope"),
                    locale=spec.get("locale", language),
                    target_region=spec.get("target_region"),
                    lip_sync_enabled=bool(spec.get("lip_sync_enabled", False)),
                    clip_storage_path=rel_clip,
                )
                ver = VideoShotVersion(
                    id=vid,
                    shot_id=sid,
                    project_id=proj.id,
                    version_number=1,
                    status=ShotStatus.SUCCEEDED,
                    prompt_snapshot=shot.visual_prompt,
                    voiceover_snapshot="",
                    caption_snapshot="",
                    duration_seconds=shot.duration_seconds,
                    requested_provider_duration_seconds=shot.duration_seconds,
                    bound_fact_ids_snapshot=(),
                    model="fake-avatar-v1",
                    resolution="720p",
                    aspect_ratio="9:16",
                    seed=None,
                    consistency_mode="text_only",
                    degraded_fields=(),
                    input_digest=f"{idx:064x}",
                    idempotency_key=f"aid-{uuid4().hex}",
                    keyframe_storage_path=None,
                    keyframe_sha256=None,
                    clip_storage_path=rel_clip,
                    clip_sha256=f"{idx:064x}",
                    clip_duration_seconds=float(shot.duration_seconds),
                    tts_storage_path=None,
                    tts_sha256=None,
                    tts_duration_seconds=None,
                    credits_reserved=0,
                    credits_settled=0,
                    credits_released=0,
                    error_code=None,
                    error_detail=None,
                    regenerate_reason=None,
                    created_at=now,
                    updated_at=now,
                    shot_kind=shot.shot_kind,
                    avatar_asset_id=shot.avatar_asset_id,
                    avatar_owner_scope=shot.avatar_owner_scope,
                    voice_asset_id=shot.voice_asset_id,
                    voice_owner_scope=shot.voice_owner_scope,
                    locale=shot.locale,
                    target_region=shot.target_region,
                    lip_sync_enabled=shot.lip_sync_enabled,
                )
                await s_repo.add_shot(shot)
                await s_repo.create_shot_version(ver)
                await s_repo.update_shot(
                    proj.id,
                    sid,
                    values={"current_version_id": vid, "current_version_number": 1},
                )
    return proj.id


def _make_executor(factory, tid: UUID, output_root: Path, assembler: _RecordingAssembler) -> VideoShotExecutor:
    return VideoShotExecutor(
        session_factory=factory,
        video_provider=object(),  # type: ignore[arg-type]
        intake=object(),  # type: ignore[arg-type]
        probe=object(),  # type: ignore[arg-type]
        assembler=assembler,  # type: ignore[arg-type]
        journal=DbVideoProjectStepJournal(factory, tenant_id=tid),
        output_root=output_root,
        tenant_id=tid,
    )


async def _persist_assemble_output(factory, tid: UUID, pid: UUID, assemble_out: dict[str, Any]) -> None:
    now = datetime.now(UTC)
    async with factory() as s, s.begin():
        with tenant_scope(tid):
            p_repo = VideoProjectRepository(s, tenant_id=tid)
            proj = await p_repo.get_for_update(pid)
            assert proj is not None
            new_steps = tuple(
                st.__class__(
                    key=st.key,
                    label=st.label,
                    gate_after=st.gate_after,
                    status=VideoStepStatus.COMPLETED,
                    output=assemble_out if st.key is StepKey.ASSEMBLE_FINAL else st.output,
                    error_code=None,
                    error_message=None,
                    started_at=st.started_at or now,
                    finished_at=now,
                )
                for st in proj.steps
            )
            updated = proj.__class__(
                **{
                    **{f: getattr(proj, f) for f in proj.__dataclass_fields__},
                    "steps": new_steps,
                    "revision": proj.revision + 1,
                }
            )
            await p_repo.save(updated)


async def test_cn_avatar_project_enforces_implicit_metadata_and_mandatory_badge(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    monkeypatch.setattr(settings, "studio_feature_avatar_dubbing", True)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    try:
        tid, _bid, _sub, sid, csrf = await _seed_and_login_tenant(
            app, factory, provider, label="w4f2aidcn"
        )
        av_id, vc_id = await _seed_talent(factory)
        pid = await _seed_project_with_shots(
            factory,
            tid,
            tmp_path,
            shot_specs=[
                {
                    "shot_kind": "avatar_talking_head",
                    "avatar_asset_id": av_id,
                    "avatar_owner_scope": "platform",
                    "voice_asset_id": vc_id,
                    "voice_owner_scope": "platform",
                    "locale": "zh-CN",
                    "target_region": "CN",
                    "duration_seconds": 15,
                }
            ],
        )

        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
            r_det = await client.get(f"/api/v1/studio/video-projects/{pid}")
            assert r_det.status_code == 200
            disc = r_det.json()["ai_disclosure"]
            assert disc is not None
            assert disc["required"] is True
            assert disc["target_region"] == "CN"
            assert disc["visible_badge_applied"] is True
            assert disc["badge_text"] == "AI 生成"
            assert disc["user_opted_out_visible_badge"] is False

            # CN opt-out rejected with 422 AI_DISCLOSURE_BADGE_REQUIRED_FOR_REGION
            r_opt = await client.put(
                f"/api/v1/studio/video-projects/{pid}/ai-disclosure",
                headers=_csrf(csrf),
                json={"visible_badge": False, "acknowledge_disclosure_responsibility": True},
            )
            assert r_opt.status_code == 422, r_opt.text
            assert r_opt.json()["code"] == "AI_DISCLOSURE_BADGE_REQUIRED_FOR_REGION"

        assembler = _RecordingAssembler()
        with tenant_scope(tid):
            asm_out = await _make_executor(factory, tid, tmp_path, assembler).assemble_multishot(
                pid, tenant_id=tid
            )
        assert len(assembler.requests) == 1
        req = assembler.requests[0]
        assert req.ai_disclosure_metadata is not None
        assert req.ai_disclosure_metadata["ai_generated"] == "true"
        assert "target_region=CN" in req.ai_disclosure_metadata["comment"]
        assert req.ai_disclosure_badge_text == "AI 生成"
        assert asm_out["data"]["ai_disclosure"]["visible_badge_applied"] is True

        asm_out["data"]["quality"] = {
            "available": True,
            "mean_volume_db": -16.0,
            "max_volume_db": -3.0,
            "silence_seconds": 0.5,
            "black_seconds": 0.0,
            "black_intervals": [],
            "has_audio": True,
        }
        await _persist_assemble_output(factory, tid, pid, asm_out)
        from app.domain.video.review import ReviewThresholds

        class _StubContactSheet:
            async def build(self, *_args: Any, **_kwargs: Any) -> Path:
                return tmp_path / "sheet.jpg"

        async with factory() as s, s.begin():
            with tenant_scope(tid):
                review_svc = VideoProjectReviewService(
                    s,
                    output_root=tmp_path,
                    thresholds=ReviewThresholds(),
                    contact_sheet=_StubContactSheet(),  # type: ignore[arg-type]
                )
                rev = await review_svc.get(pid)
                assert rev.verdict in ("pass", "warn"), f"checks={[(c.key, c.status, c.detail) for c in rev.checks]}"
                env = await DeliveryEnvelopeService(
                    s,
                    output_root=tmp_path,
                    review_service=review_svc,
                    tenant_id=tid,
                ).mint_if_review_passed(pid)
                assert env is not None
                assert env.ai_disclosure is not None
                assert env.ai_disclosure["visible_badge_applied"] is True
                assert env.ai_disclosure["target_region"] == "CN"
                assert env.ai_disclosure["policy_version"] == "avatar-rights-v1"
    finally:
        await engine.dispose()


async def test_us_avatar_project_default_badge_opt_out_audit_and_missing_region_rejected(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    monkeypatch.setattr(settings, "studio_feature_avatar_dubbing", True)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    try:
        tid, _bid, _sub, sid, csrf = await _seed_and_login_tenant(
            app, factory, provider, label="w4f2aidus"
        )
        av_id, vc_id = await _seed_talent(factory)
        us_pid = await _seed_project_with_shots(
            factory,
            tid,
            tmp_path,
            shot_specs=[
                {
                    "shot_kind": "avatar_talking_head",
                    "avatar_asset_id": av_id,
                    "avatar_owner_scope": "platform",
                    "voice_asset_id": vc_id,
                    "voice_owner_scope": "platform",
                    "locale": "en-US",
                    "target_region": "US",
                    "duration_seconds": 15,
                }
            ],
            language="en-US",
        )
        mixed_pid = await _seed_project_with_shots(
            factory,
            tid,
            tmp_path,
            shot_specs=[
                {"shot_kind": "avatar_talking_head", "avatar_asset_id": av_id, "avatar_owner_scope": "platform", "locale": "en-US", "target_region": "US", "duration_seconds": 7},
                {"shot_kind": "standard_gen", "lip_sync_enabled": True, "locale": "zh-CN", "target_region": "CN", "duration_seconds": 8},
            ],
        )
        noreg_pid = await _seed_project_with_shots(
            factory,
            tid,
            tmp_path,
            shot_specs=[
                {"shot_kind": "standard_gen", "lip_sync_enabled": True, "locale": "zh-CN", "target_region": None, "duration_seconds": 15}
            ],
        )
        std_pid = await _seed_project_with_shots(
            factory,
            tid,
            tmp_path,
            shot_specs=[{"shot_kind": "standard_gen", "locale": "zh-CN", "target_region": None, "duration_seconds": 15}],
        )

        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)

            # Pure standard_gen project has ai_disclosure = None
            r_std = await client.get(f"/api/v1/studio/video-projects/{std_pid}")
            assert r_std.status_code == 200
            assert r_std.json()["ai_disclosure"] is None

            # Mixed US + CN picks CN (strictest)
            r_mix = await client.get(f"/api/v1/studio/video-projects/{mixed_pid}")
            assert r_mix.status_code == 200
            assert r_mix.json()["ai_disclosure"]["target_region"] == "CN"
            assert r_mix.json()["ai_disclosure"]["visible_badge_applied"] is True
            r_mix_opt = await client.put(
                f"/api/v1/studio/video-projects/{mixed_pid}/ai-disclosure",
                headers=_csrf(csrf),
                json={"visible_badge": False, "acknowledge_disclosure_responsibility": True},
            )
            assert r_mix_opt.status_code == 422
            assert r_mix_opt.json()["code"] == "AI_DISCLOSURE_BADGE_REQUIRED_FOR_REGION"

            # Missing CSRF rejected
            r_nocsrf = await client.put(
                f"/api/v1/studio/video-projects/{us_pid}/ai-disclosure",
                headers={"Origin": HTTPS_ORIGIN},
                json={"visible_badge": False, "acknowledge_disclosure_responsibility": True},
            )
            assert r_nocsrf.status_code == 403

            # US opt-out without ack rejected
            r_noack = await client.put(
                f"/api/v1/studio/video-projects/{us_pid}/ai-disclosure",
                headers=_csrf(csrf),
                json={"visible_badge": False, "acknowledge_disclosure_responsibility": False},
            )
            assert r_noack.status_code == 422
            assert r_noack.json()["code"] == "AI_DISCLOSURE_ACK_REQUIRED"

            # US opt-out WITH ack succeeds & writes audit
            r_ok = await client.put(
                f"/api/v1/studio/video-projects/{us_pid}/ai-disclosure",
                headers=_csrf(csrf),
                json={"visible_badge": False, "acknowledge_disclosure_responsibility": True},
            )
            assert r_ok.status_code == 200, r_ok.text
            assert r_ok.json()["visible_badge_applied"] is False
            assert r_ok.json()["user_opted_out_visible_badge"] is True
            assert r_ok.json()["required"] is True

            # Feature disabled returns 404 AVATAR_DUBBING_NOT_ENABLED
            monkeypatch.setattr(settings, "studio_feature_avatar_dubbing", False)
            r_off = await client.put(
                f"/api/v1/studio/video-projects/{us_pid}/ai-disclosure",
                headers=_csrf(csrf),
                json={"visible_badge": True, "acknowledge_disclosure_responsibility": False},
            )
            assert r_off.status_code == 404
            assert r_off.json()["code"] == "AVATAR_DUBBING_NOT_ENABLED"
            monkeypatch.setattr(settings, "studio_feature_avatar_dubbing", True)

        # Verify opt-out audit row exists
        async with factory() as s:
            audits = list(
                await s.scalars(
                    select(TalentLicenseAuditEventRecord).where(
                        TalentLicenseAuditEventRecord.tenant_id == tid,
                        TalentLicenseAuditEventRecord.action == "ai_disclosure_visible_badge_opt_out",
                    )
                )
            )
            assert len(audits) == 1

        # Assemble US opted-out project -> NO badge, implicit metadata STILL present
        us_asm = _RecordingAssembler()
        with tenant_scope(tid):
            us_out = await _make_executor(factory, tid, tmp_path, us_asm).assemble_multishot(
                us_pid, tenant_id=tid
            )
        assert us_asm.requests[0].ai_disclosure_badge_text is None
        assert us_asm.requests[0].ai_disclosure_metadata is not None
        assert us_asm.requests[0].ai_disclosure_metadata["ai_generated"] == "true"
        assert "visible_badge=false" in us_asm.requests[0].ai_disclosure_metadata["comment"]
        assert us_out["data"]["ai_disclosure"]["user_opted_out_visible_badge"] is True

        # Assemble missing-region lip-sync project -> blocked with TALENT_LICENSE_REGION_REQUIRED
        noreg_asm = _RecordingAssembler()
        with tenant_scope(tid), pytest.raises(StepBlocked) as exc_info:
            await _make_executor(factory, tid, tmp_path, noreg_asm).assemble_multishot(
                noreg_pid, tenant_id=tid
            )
        assert exc_info.value.code == "TALENT_LICENSE_REGION_REQUIRED"
        assert noreg_asm.requests == []

        # Assemble pure standard_gen project -> golden baseline (no metadata, no badge, no ai_disclosure key)
        std_asm = _RecordingAssembler()
        with tenant_scope(tid):
            std_out = await _make_executor(factory, tid, tmp_path, std_asm).assemble_multishot(
                std_pid, tenant_id=tid
            )
        assert std_asm.requests[0].ai_disclosure_metadata is None
        assert std_asm.requests[0].ai_disclosure_badge_text is None
        assert "ai_disclosure" not in std_out["data"]
    finally:
        await engine.dispose()


async def test_us_opt_out_then_adding_cn_shot_forces_cn_badge_on_assemble_while_explicit_opt_out_still_422(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """R3: stale non-CN opt-out is ignored once final region escalates to CN (visible_badge=None)."""
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    monkeypatch.setattr(settings, "studio_feature_avatar_dubbing", True)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    try:
        tid, _bid, _sub, sid, csrf = await _seed_and_login_tenant(
            app, factory, provider, label="w4f2r3"
        )
        pid = await _seed_project_with_shots(
            factory,
            tid,
            tmp_path,
            language="en-US",
            shot_specs=[
                {"shot_kind": "avatar_talking_head", "locale": "en-US", "target_region": "US", "duration_seconds": 10}
            ],
        )

        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
            r_opt = await client.put(
                f"/api/v1/studio/video-projects/{pid}/ai-disclosure",
                headers=_csrf(csrf),
                json={"visible_badge": False, "acknowledge_disclosure_responsibility": True},
            )
            assert r_opt.status_code == 200, r_opt.text
            assert r_opt.json()["visible_badge_applied"] is False
            assert r_opt.json()["user_opted_out_visible_badge"] is True

        # Escalate project region by adding a CN lip-sync shot
        now = datetime.now(UTC)
        clip_path = tmp_path / "tenants" / str(tid) / str(pid) / "clips" / "shot-cn.mp4"
        clip_path.parent.mkdir(parents=True, exist_ok=True)
        clip_path.write_bytes(b"fake-cn-clip")
        rel_clip = str(clip_path.relative_to(tmp_path))
        with tenant_scope(tid):
            async with factory() as s, s.begin():
                s_repo = VideoShotRepository(s, tenant_id=tid)
                sid_cn = uuid4()
                vid_cn = uuid4()
                await s_repo.add_shot(
                    VideoShot(
                        id=sid_cn,
                        project_id=pid,
                        position=2,
                        visual_prompt="CN lip sync",
                        voiceover_text="",
                        caption_text="",
                        duration_seconds=5,
                        transition_type=TransitionType.NONE,
                        transition_duration_seconds=0.0,
                        bound_fact_ids=(),
                        status=ShotStatus.SUCCEEDED,
                        current_version_id=None,
                        current_version_number=0,
                        invalidated_downstream=False,
                        created_at=now,
                        updated_at=now,
                        shot_kind=ShotKind.STANDARD_GEN,
                        locale="zh-CN",
                        target_region="CN",
                        lip_sync_enabled=True,
                        clip_storage_path=rel_clip,
                    )
                )
                await s_repo.create_shot_version(
                    VideoShotVersion(
                        id=vid_cn,
                        shot_id=sid_cn,
                        project_id=pid,
                        version_number=1,
                        status=ShotStatus.SUCCEEDED,
                        prompt_snapshot="CN lip sync",
                        voiceover_snapshot="",
                        caption_snapshot="",
                        duration_seconds=5,
                        requested_provider_duration_seconds=5,
                        bound_fact_ids_snapshot=(),
                        model="fake-video-v1",
                        resolution="720p",
                        aspect_ratio="9:16",
                        seed=None,
                        consistency_mode="text_only",
                        degraded_fields=(),
                        input_digest="e" * 64,
                        idempotency_key=f"cn-{uuid4().hex}",
                        keyframe_storage_path=None,
                        keyframe_sha256=None,
                        clip_storage_path=rel_clip,
                        clip_sha256="f" * 64,
                        clip_duration_seconds=5.0,
                        tts_storage_path=None,
                        tts_sha256=None,
                        tts_duration_seconds=None,
                        credits_reserved=0,
                        credits_settled=0,
                        credits_released=0,
                        error_code=None,
                        error_detail=None,
                        regenerate_reason=None,
                        created_at=now,
                        updated_at=now,
                        shot_kind=ShotKind.STANDARD_GEN,
                        locale="zh-CN",
                        target_region="CN",
                        lip_sync_enabled=True,
                    )
                )
                await s_repo.update_shot(
                    pid, sid_cn, values={"current_version_id": vid_cn, "current_version_number": 1}
                )

        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
            r_det = await client.get(f"/api/v1/studio/video-projects/{pid}")
            assert r_det.status_code == 200, r_det.text
            disc = r_det.json()["ai_disclosure"]
            assert disc is not None
            assert disc["target_region"] == "CN"
            assert disc["visible_badge_applied"] is True
            assert disc["badge_text"] == "AI-generated"
            assert disc["user_opted_out_visible_badge"] is False

            # Explicit PUT visible_badge=False must STILL return 422
            r_cn_off = await client.put(
                f"/api/v1/studio/video-projects/{pid}/ai-disclosure",
                headers=_csrf(csrf),
                json={"visible_badge": False, "acknowledge_disclosure_responsibility": True},
            )
            assert r_cn_off.status_code == 422
            assert r_cn_off.json()["code"] == "AI_DISCLOSURE_BADGE_REQUIRED_FOR_REGION"

        # Assemble succeeds with CN mandatory badge and metadata
        asm = _RecordingAssembler()
        with tenant_scope(tid):
            out = await _make_executor(factory, tid, tmp_path, asm).assemble_multishot(
                pid, tenant_id=tid
            )
        assert asm.requests[0].ai_disclosure_badge_text == "AI-generated"
        assert asm.requests[0].ai_disclosure_metadata is not None
        assert asm.requests[0].ai_disclosure_metadata["ai_generated"] == "true"
        assert "target_region=CN" in asm.requests[0].ai_disclosure_metadata["comment"]
        assert "visible_badge=true" in asm.requests[0].ai_disclosure_metadata["comment"]
        assert out["data"]["ai_disclosure"]["visible_badge_applied"] is True
        assert out["data"]["ai_disclosure"]["target_region"] == "CN"
    finally:
        await engine.dispose()


async def test_crop_reframe_enforces_ai_disclosure_and_envelope_parity(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """R1: crop_reframe passes AI disclosure metadata/badge to assembler and keeps envelope in sync."""
    from app.application.aspect_derivation import (
        derive_aspect_ratios,
        execute_aspect_reframe_project,
    )
    from app.application.delivery_envelopes import DeliveryEnvelopeService
    from app.application.video_project_reviews import VideoProjectReviewService
    from app.domain.video.review import ReviewThresholds

    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    monkeypatch.setattr(settings, "studio_feature_avatar_dubbing", True)
    monkeypatch.setattr(settings, "studio_feature_multi_aspect_ratio", True)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    try:
        tid, _bid, _sub, sid, csrf = await _seed_and_login_tenant(
            app, factory, provider, label="w4f2r1"
        )
        # Grant credits for aspect_reframe reserve/settle
        async with factory() as s, s.begin():
            await s.execute(
                text(
                    "INSERT INTO tenant_points_accounts (tenant_id, synthetic_credit_limit, updated_at) "
                    "VALUES (:tid, 10000, :now) "
                    "ON CONFLICT (tenant_id) DO UPDATE SET synthetic_credit_limit = 10000"
                ),
                {"tid": tid, "now": datetime.now(UTC)},
            )

        cn_pid = await _seed_project_with_shots(
            factory,
            tid,
            tmp_path,
            language="zh-CN",
            shot_specs=[
                {"shot_kind": "avatar_talking_head", "locale": "zh-CN", "target_region": "CN", "duration_seconds": 15}
            ],
        )
        us_pid = await _seed_project_with_shots(
            factory,
            tid,
            tmp_path,
            language="en-US",
            shot_specs=[
                {"shot_kind": "avatar_talking_head", "locale": "en-US", "target_region": "US", "duration_seconds": 15}
            ],
        )
        std_pid = await _seed_project_with_shots(
            factory,
            tid,
            tmp_path,
            language="zh-CN",
            shot_specs=[
                {"shot_kind": "standard_gen", "locale": "zh-CN", "target_region": None, "duration_seconds": 15}
            ],
        )

        # Mark parents completed with final artifact
        for p_id in (cn_pid, us_pid, std_pid):
            init_asm = _RecordingAssembler()
            with tenant_scope(tid):
                asm_out = await _make_executor(factory, tid, tmp_path, init_asm).assemble_multishot(
                    p_id, tenant_id=tid
                )
            await _persist_assemble_output(factory, tid, p_id, asm_out)

        # Opt out visible badge on US parent
        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
            r_opt = await client.put(
                f"/api/v1/studio/video-projects/{us_pid}/ai-disclosure",
                headers=_csrf(csrf),
                json={"visible_badge": False, "acknowledge_disclosure_responsibility": True},
            )
            assert r_opt.status_code == 200, r_opt.text

        # Derive & execute crop_reframe for CN, US(opted-out), and pure standard_gen
        for label, src_id, expect_meta, expect_badge in (
            ("cn", cn_pid, True, "AI 生成"),
            ("us", us_pid, True, None),
            ("std", std_pid, False, None),
        ):
            with tenant_scope(tid):
                async with factory() as s, s.begin():
                    derived = await derive_aspect_ratios(
                        s,
                        tenant_id=tid,
                        source_project_id=src_id,
                        target_aspect_ratios=["16:9"],
                        mode="crop_reframe",
                        crop_anchor="center",
                        output_root=tmp_path,
                    )
                    child_id = derived[0].project_id
                    assert child_id is not None

            rec_asm = _RecordingAssembler()
            with tenant_scope(tid):
                child = await execute_aspect_reframe_project(
                    factory,
                    tenant_id=tid,
                    child_project_id=child_id,
                    output_root=tmp_path,
                    assembler=rec_asm,
                )
            assert child is not None and len(rec_asm.requests) == 1, f"failed for {label}"
            req = rec_asm.requests[0]
            if expect_meta:
                assert req.ai_disclosure_metadata is not None, f"{label} missing ai_disclosure_metadata"
                assert req.ai_disclosure_metadata["ai_generated"] == "true"
                assert req.ai_disclosure_badge_text == expect_badge
                asm_step = next(st for st in child.steps if st.key.value == "assemble_final")
                assert isinstance(asm_step.output, dict)
                step_disc = asm_step.output["data"]["ai_disclosure"]
                assert step_disc["implicit_metadata_applied"] is True
                assert step_disc["visible_badge_applied"] is (expect_badge is not None)
                assert child.brief["ai_disclosure"]["visible_badge_applied"] is (expect_badge is not None)
                with tenant_scope(tid):
                    async with factory() as s:
                        class _NoopCs:
                            async def render(self, *_a, **_kw):
                                raise RuntimeError("unused")

                        env_svc = DeliveryEnvelopeService(
                            s,
                            output_root=tmp_path,
                            review_service=VideoProjectReviewService(
                                s,
                                output_root=tmp_path,
                                thresholds=ReviewThresholds(),
                                contact_sheet=_NoopCs(),  # type: ignore[arg-type]
                            ),
                            tenant_id=tid,
                        )
                        from app.application.delivery_envelopes import DeliveryEnvelopeNotReady

                        try:
                            env_obj, _ = await env_svc.get_verified_latest(child_id)
                        except DeliveryEnvelopeNotReady:
                            env_obj = None
                        if env_obj is not None:
                            assert env_obj.ai_disclosure is not None
                            assert env_obj.ai_disclosure["visible_badge_applied"] is (expect_badge is not None)
            else:
                assert req.ai_disclosure_metadata is None
                assert req.ai_disclosure_badge_text is None
                asm_step = next(st for st in child.steps if st.key.value == "assemble_final")
                assert isinstance(asm_step.output, dict)
                assert "ai_disclosure" not in asm_step.output["data"]
    finally:
        await engine.dispose()

