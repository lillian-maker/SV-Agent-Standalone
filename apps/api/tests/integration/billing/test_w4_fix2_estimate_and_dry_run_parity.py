"""TDD integration tests for W4-FIX2 item 3: estimate, dry_run, and ledger reserve parity."""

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
from app.application.video_shots import VideoShotService
from app.domain.billing.sell_price_card import (
    SellPriceCard,
    SellPriceCardRegistry,
    load_sell_price_card_registry,
)
from app.domain.identity.web_session import WEB_SESSION_COOKIE_NAME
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

_SNAPSHOT_TABLES = (
    "video_projects",
    "video_project_shots",
    "points_ledger_entries",
    "video_project_outbox_events",
    "studio_idempotency_records",
    "tenant_rate_limit_windows",
    "talent_license_audit_events",
)


async def _db_counts(factory, tenant_id: UUID) -> dict[str, int]:
    counts: dict[str, int] = {}
    async with factory() as s:
        for tbl in _SNAPSHOT_TABLES:
            if tbl in ("video_project_shots",):
                val = await s.scalar(
                    text(
                        "SELECT COUNT(*) FROM video_project_shots vps "
                        "JOIN video_projects vp ON vp.id = vps.project_id "
                        "WHERE vp.tenant_id = :tid"
                    ),
                    {"tid": tenant_id},
                )
            else:
                val = await s.scalar(
                    text(f"SELECT COUNT(*) FROM {tbl} WHERE tenant_id = :tid"),
                    {"tid": tenant_id},
                )
            counts[tbl] = int(val or 0)
    return counts


class _FakeVideoProvider:
    provider_label = "fake-video"

    async def submit(self, req) -> VideoSubmission:
        return VideoSubmission(
            provider="fake-video",
            model=req.model,
            task_id=f"tv-{uuid4().hex[:8]}",
            state=VideoTaskState.RUNNING,
        )

    async def get_status(self, sub: VideoSubmission) -> VideoTaskStatus:
        return VideoTaskStatus(
            task_id=sub.task_id,
            state=VideoTaskState.SUCCEEDED,
            output_url="https://example.invalid/clip.mp4",
            usage={"duration_seconds": 5.0},
        )


class _FakeIntake:
    async def download(self, _url: str, destination_dir: Path) -> DownloadedMedia:
        destination_dir.mkdir(parents=True, exist_ok=True)
        p = destination_dir / "dl.mp4"
        data = b"fake-video-bytes"
        p.write_bytes(data)
        import hashlib

        return DownloadedMedia(
            path=p,
            sha256=hashlib.sha256(data).hexdigest(),
            size_bytes=len(data),
            mime_type="video/mp4",
        )


class _FakeProbe:
    async def probe(self, media: DownloadedMedia) -> MediaProbeResult:
        return MediaProbeResult(
            duration_seconds=5.0,
            width=720,
            height=1280,
            video_codec="h264",
            has_audio=True,
        )

    async def probe_audio(self, media: DownloadedMedia) -> MediaProbeResult:
        return MediaProbeResult(
            duration_seconds=5.0,
            width=None,
            height=None,
            video_codec=None,
            has_audio=True,
        )


class _FakeAssembler:
    async def compose(self, req) -> MediaAssemblyResult:
        req.output_path.parent.mkdir(parents=True, exist_ok=True)
        data = b"fake-final"
        req.output_path.write_bytes(data)
        import hashlib

        return MediaAssemblyResult(
            path=req.output_path,
            sha256=hashlib.sha256(data).hexdigest(),
            size_bytes=len(data),
            duration_seconds=15.0,
            width=req.width,
            height=req.height,
            video_codec="h264",
            has_audio=True,
        )


async def _seed_talent(factory) -> tuple[UUID, UUID]:
    sfx = uuid4().hex[:6]
    async with factory() as s, s.begin():
        av = await upsert_platform_talent_asset(
            s,
            asset_code=f"w4f2-est-av-{sfx}",
            subject_type="avatar_likeness",
            source_kind="platform_stock_licensed",
            provider_catalog_ref=f"fake-est-av-{sfx}",
            display_label="Est Avatar",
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
            asset_code=f"w4f2-est-vc-{sfx}",
            subject_type="voice",
            source_kind="platform_stock_licensed",
            provider_catalog_ref=f"fake-est-vc-{sfx}",
            display_label="Est Voice",
            supported_locales=["zh-CN", "en-US"],
            allowed_shot_kinds=["standard_gen", "avatar_talking_head", "product_holding_live"],
            allowed_regions=["CN", "US"],
            rights_status="authorized",
            review_status="approved",
            actor_age_verified_adult=True,
            actor_id="ops",
        )
    return av.id, vc.id


async def _grant_credits(factory, tid: UUID, limit: int = 100000) -> None:
    async with factory() as s, s.begin():
        await s.execute(
            text(
                "INSERT INTO tenant_points_accounts "
                "(tenant_id, synthetic_credit_limit, updated_at) "
                "VALUES (:tid, :lim, :now) "
                "ON CONFLICT (tenant_id) DO UPDATE SET synthetic_credit_limit = :lim"
            ),
            {"tid": tid, "lim": limit, "now": datetime.now(UTC)},
        )


async def _ledger_reserved_sum(factory, tid: UUID, pid: UUID) -> int:
    async with factory() as s:
        rows = list(
            await s.scalars(
                select(PointsLedgerEntryRecord).where(
                    PointsLedgerEntryRecord.tenant_id == tid,
                    PointsLedgerEntryRecord.project_id == pid,
                    PointsLedgerEntryRecord.entry_type == "reserve",
                )
            )
        )
        return sum(int(r.credits) for r in rows)


async def _seed_completed_source_with_shot(
    factory,
    tid: UUID,
    output_root: Path,
    *,
    shot_kind: ShotKind = ShotKind.STANDARD_GEN,
    avatar_id: UUID | None = None,
    voice_id: UUID | None = None,
    voiceover_text: str = "温和舒适",
    duration_seconds: int = 5,
    shot_count: int = 3,
) -> UUID:
    now = datetime.now(UTC)
    proj = VideoProject.create(
        scene=SceneKey.FAST_MODE,
        title="Parity Source",
        brief={
            "prompt": "Parity",
            "aspect_ratio": "9:16",
            "duration_seconds": duration_seconds * shot_count,
            "language": "zh-CN",
            "target_region": "US",
        },
        now=now,
        fact_binding_mode=FactBindingMode.EXEMPT,
        target_duration_seconds=duration_seconds * shot_count,
        sell_price_card_version="sell-provisional-v3",
    )
    clip_dir = output_root / "tenants" / str(tid) / str(proj.id) / "clips"
    clip_dir.mkdir(parents=True, exist_ok=True)
    final_file = output_root / "tenants" / str(tid) / str(proj.id) / "final.mp4"
    final_file.write_bytes(b"fake-final")
    rel_final = str(final_file.relative_to(output_root))
    steps = tuple(
        s.__class__(
            key=s.key,
            label=s.label,
            gate_after=s.gate_after,
            status=VideoStepStatus.COMPLETED,
            output={"data": {"storage_path": rel_final, "duration_seconds": 15.0}}
            if s.key is StepKey.ASSEMBLE_FINAL
            else {"ok": True},
            error_code=None,
            error_message=None,
            started_at=now,
            finished_at=now,
        )
        for s in proj.steps
    )
    completed = proj.__class__(
        **{
            **{f: getattr(proj, f) for f in proj.__dataclass_fields__},
            "status": VideoProjectStatus.COMPLETED,
            "steps": steps,
        }
    )
    async with factory() as s, s.begin():
        with tenant_scope(tid):
            await VideoProjectRepository(s, tenant_id=tid).add(completed)
            s_repo = VideoShotRepository(s, tenant_id=tid)
            for idx in range(1, shot_count + 1):
                cf = clip_dir / f"shot-{idx}.mp4"
                cf.write_bytes(b"fake-clip")
                rel_clip = str(cf.relative_to(output_root))
                sid = uuid4()
                vid = uuid4()
                shot = VideoShot(
                    id=sid,
                    project_id=proj.id,
                    position=idx,
                    visual_prompt=f"Shot {idx}",
                    voiceover_text=voiceover_text,
                    caption_text=voiceover_text,
                    duration_seconds=duration_seconds,
                    transition_type=TransitionType.NONE,
                    transition_duration_seconds=0.0,
                    bound_fact_ids=(),
                    status=ShotStatus.SUCCEEDED,
                    current_version_id=None,
                    current_version_number=0,
                    invalidated_downstream=False,
                    created_at=now,
                    updated_at=now,
                    shot_kind=shot_kind,
                    avatar_asset_id=avatar_id if shot_kind is not ShotKind.STANDARD_GEN else None,
                    avatar_owner_scope="platform" if shot_kind is not ShotKind.STANDARD_GEN else None,
                    voice_asset_id=voice_id,
                    voice_owner_scope="platform" if voice_id else None,
                    locale="zh-CN",
                    target_region="US",
                    clip_storage_path=rel_clip,
                )
                ver = VideoShotVersion(
                    id=vid,
                    shot_id=sid,
                    project_id=proj.id,
                    version_number=1,
                    status=ShotStatus.SUCCEEDED,
                    prompt_snapshot=shot.visual_prompt,
                    voiceover_snapshot=voiceover_text,
                    caption_snapshot=voiceover_text,
                    duration_seconds=duration_seconds,
                    requested_provider_duration_seconds=duration_seconds,
                    bound_fact_ids_snapshot=(),
                    model="fake-avatar-v1",
                    resolution="720p",
                    aspect_ratio="9:16",
                    seed=None,
                    consistency_mode="text_only",
                    degraded_fields=(),
                    input_digest=f"{idx:064x}",
                    idempotency_key=f"ps-{uuid4().hex}",
                    keyframe_storage_path=None,
                    keyframe_sha256=None,
                    clip_storage_path=rel_clip,
                    clip_sha256=f"{idx:064x}",
                    clip_duration_seconds=float(duration_seconds),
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
                    locale="zh-CN",
                    target_region="US",
                )
                await s_repo.add_shot(shot)
                await s_repo.create_shot_version(ver)
                await s_repo.update_shot(
                    proj.id,
                    sid,
                    values={"current_version_id": vid, "current_version_number": 1},
                )
    return proj.id


async def test_estimate_shot_specs_matches_actual_ledger_reserves_for_avatar_and_lipsync(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    monkeypatch.setattr(settings, "studio_feature_avatar_dubbing", True)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    monkeypatch.setattr(settings, "paid_calls_enabled", True)
    try:
        tid, _bid, _sub, sid, csrf = await _seed_and_login_tenant(
            app, factory, provider, label="w4f2estav"
        )
        await _grant_credits(factory, tid)
        av_id, vc_id = await _seed_talent(factory)

        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)

            # Backward compat: no shot_specs keeps baseline credits (15s standard 3x5s = 3*5*25 + 3*4 = 387)
            r_base = await client.post(
                "/api/v1/credits/estimate",
                headers=_csrf(csrf),
                json={
                    "target_duration_seconds": 15,
                    "aspect_ratio": "9:16",
                    "shot_count": 3,
                    "quality_tier": "standard",
                    "include_voiceover": True,
                },
            )
            assert r_base.status_code == 200, r_base.text
            assert r_base.json()["estimated_credits"] == 387

            # Mixed avatar + lip_sync shot_specs estimate (ignores shot_durations!)
            shot_specs = [
                {"duration_seconds": 5, "shot_kind": "avatar_talking_head", "lip_sync_enabled": True},
                {"duration_seconds": 5, "shot_kind": "avatar_talking_head", "lip_sync_enabled": False},
                {"duration_seconds": 5, "shot_kind": "standard_gen", "lip_sync_enabled": True},
            ]
            r_est = await client.post(
                "/api/v1/credits/estimate",
                headers=_csrf(csrf),
                json={
                    "target_duration_seconds": 15,
                    "aspect_ratio": "9:16",
                    "shot_count": 3,
                    "quality_tier": "standard",
                    "include_voiceover": True,
                    "shot_durations": [1, 1, 13],  # ignored when shot_specs provided
                    "shot_specs": shot_specs,
                },
            )
            assert r_est.status_code == 200, r_est.text
            est_body = r_est.json()
            assert est_body["provisional"] is True
            assert est_body["price_card_version"] == "sell-provisional-v3"
            # Expected:
            # avatar_talking_head 5s*40*2 = 400
            # standard_gen 5s*25 = 125
            # dubbing_tts: 3*8 = 24 (licensed voice required for avatar/lip-sync shots)
            # lip_sync: 5s*20*2 = 200
            # total = 749
            assert est_body["estimated_credits"] == 749
            assert sum(b["credits"] for b in est_body["breakdown"]) == 749

            # Now execute those exact 3 shots and verify actual ledger reserves equal estimate!
            r_p = await client.post(
                "/api/v1/studio/video-projects",
                headers=_csrf(csrf, idem=f"p-{uuid4().hex}"),
                json={
                    "title": "Avatar LipSync Parity",
                    "target_duration_seconds": 15,
                    "aspect_ratio": "9:16",
                    "fast_mode": True,
                },
            )
            assert r_p.status_code == 201
            pid = UUID(r_p.json()["id"])

            for spec in shot_specs:
                payload = {
                    "visual_prompt": "Demo shot",
                    "voiceover_text": "温和舒适",
                    "duration_seconds": spec["duration_seconds"],
                    "shot_kind": spec["shot_kind"],
                    "lip_sync_enabled": spec["lip_sync_enabled"],
                    "voice_asset_id": str(vc_id),
                    "voice_owner_scope": "platform",
                    "locale": "zh-CN",
                    "target_region": "CN",
                }
                if spec["shot_kind"] != "standard_gen":
                    payload["avatar_asset_id"] = str(av_id)
                    payload["avatar_owner_scope"] = "platform"
                r_s = await client.post(
                    f"/api/v1/video-projects/{pid}/shots",
                    headers=_csrf(csrf),
                    json=payload,
                )
                assert r_s.status_code == 201, r_s.text

        with tenant_scope(tid):
            async with factory() as s, s.begin():
                plan = await VideoShotService(
                    s, tenant_id=tid
                ).dispatch_generate_all_shots_with_queue(pid, enqueue_overflow=False)
            executor = VideoShotExecutor(
                session_factory=factory,
                video_provider=_FakeVideoProvider(),  # type: ignore[arg-type]
                tts_provider=FakeDubbingTtsProvider(),  # type: ignore[arg-type]
                dubbing_tts_provider=FakeDubbingTtsProvider(),  # type: ignore[arg-type]
                avatar_provider=FakeAvatarProvider(),  # type: ignore[arg-type]
                default_voice_id="voice-warm-zh-1",
                intake=_FakeIntake(),  # type: ignore[arg-type]
                probe=_FakeProbe(),  # type: ignore[arg-type]
                assembler=_FakeAssembler(),  # type: ignore[arg-type]
                journal=DbVideoProjectStepJournal(factory, tenant_id=tid),
                output_root=tmp_path,
                budget_limits=BudgetLimits(max_video_seconds=120, max_paid_submits=30, max_credits=10000),
                requeue_on_poll_pending=False,
                tenant_id=tid,
            )
            for disp in plan.dispatched:
                ver = await executor.execute_shot_version(pid, disp.version.id, tenant_id=tid)
                assert ver.status is ShotStatus.SUCCEEDED, f"{ver.error_code}: {ver.error_detail}"

        actual_reserved = await _ledger_reserved_sum(factory, tid, pid)
        assert actual_reserved == est_body["estimated_credits"]
    finally:
        await engine.dispose()


async def test_derive_locales_and_aspect_dry_run_no_writes_and_match_ledger(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    monkeypatch.setattr(settings, "studio_feature_avatar_dubbing", True)
    monkeypatch.setattr(settings, "studio_feature_multi_aspect_ratio", True)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    monkeypatch.setattr(settings, "paid_calls_enabled", True)
    try:
        tid, _bid, _sub, sid, csrf = await _seed_and_login_tenant(
            app, factory, provider, label="w4f2dry"
        )
        await _grant_credits(factory, tid)
        av_id, vc_id = await _seed_talent(factory)
        src_pid = await _seed_completed_source_with_shot(
            factory, tid, tmp_path, shot_kind=ShotKind.STANDARD_GEN, voice_id=vc_id
        )

        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)

            # --- derive-locales dry_run (no Idempotency-Key!) ---
            snap_before_loc = await _db_counts(factory, tid)
            r_dry_loc = await client.post(
                f"/api/v1/studio/video-projects/{src_pid}/derive-locales",
                headers=_csrf(csrf),
                json={
                    "target_locale": "en-US",
                    "target_region": "US",
                    "derivation_mode": "dub_and_lipsync",
                    "voice_asset_id": str(vc_id),
                    "voice_owner_scope": "platform",
                    "avatar_asset_id": str(av_id),
                    "avatar_owner_scope": "platform",
                    "dry_run": True,
                },
            )
            assert r_dry_loc.status_code == 200, r_dry_loc.text
            assert await _db_counts(factory, tid) == snap_before_loc
            dry_loc_credits = r_dry_loc.json()["estimated_credits"]
            assert r_dry_loc.json()["dry_run"] is True
            assert r_dry_loc.json()["project_id"] is None

            # Real derive-locales must equal dry_run
            r_real_loc = await client.post(
                f"/api/v1/studio/video-projects/{src_pid}/derive-locales",
                headers=_csrf(csrf, idem=f"dl-{uuid4().hex}"),
                json={
                    "target_locale": "en-US",
                    "target_region": "US",
                    "derivation_mode": "dub_and_lipsync",
                    "voice_asset_id": str(vc_id),
                    "voice_owner_scope": "platform",
                    "avatar_asset_id": str(av_id),
                    "avatar_owner_scope": "platform",
                },
            )
            assert r_real_loc.status_code == 201, r_real_loc.text
            assert r_real_loc.json()["estimated_credits"] == dry_loc_credits
            loc_child_id = UUID(r_real_loc.json()["project_id"])

            # Execute derived child shots -> ledger reserves must equal estimate!
            with tenant_scope(tid):
                async with factory() as s, s.begin():
                    plan = await VideoShotService(
                        s, tenant_id=tid
                    ).dispatch_generate_all_shots_with_queue(loc_child_id, enqueue_overflow=False)
                executor = VideoShotExecutor(
                    session_factory=factory,
                    video_provider=_FakeVideoProvider(),  # type: ignore[arg-type]
                    tts_provider=FakeDubbingTtsProvider(),  # type: ignore[arg-type]
                    dubbing_tts_provider=FakeDubbingTtsProvider(),  # type: ignore[arg-type]
                    avatar_provider=FakeAvatarProvider(),  # type: ignore[arg-type]
                    default_voice_id="voice-warm-zh-1",
                    intake=_FakeIntake(),  # type: ignore[arg-type]
                    probe=_FakeProbe(),  # type: ignore[arg-type]
                    assembler=_FakeAssembler(),  # type: ignore[arg-type]
                    journal=DbVideoProjectStepJournal(factory, tenant_id=tid),
                    output_root=tmp_path,
                    budget_limits=BudgetLimits(max_video_seconds=120, max_paid_submits=30, max_credits=10000),
                    requeue_on_poll_pending=False,
                    tenant_id=tid,
                )
                for disp in plan.dispatched:
                    ver = await executor.execute_shot_version(
                        loc_child_id, disp.version.id, tenant_id=tid
                    )
                    assert ver.status is ShotStatus.SUCCEEDED, f"{ver.error_code}: {ver.error_detail}"

            assert await _ledger_reserved_sum(factory, tid, loc_child_id) == dry_loc_credits

            # --- derive-aspect-ratios dry_run (no Idempotency-Key!) ---
            snap_before_ar = await _db_counts(factory, tid)
            r_dry_ar = await client.post(
                f"/api/v1/studio/video-projects/{src_pid}/derive-aspect-ratios",
                headers=_csrf(csrf),
                json={"target_aspect_ratios": ["16:9"], "mode": "crop_reframe", "dry_run": True},
            )
            assert r_dry_ar.status_code == 200, r_dry_ar.text
            assert await _db_counts(factory, tid) == snap_before_ar
            dry_ar_credits = r_dry_ar.json()["total_estimated_credits"]
            assert r_dry_ar.json()["dry_run"] is True
            assert r_dry_ar.json()["derived"][0]["project_id"] is None

            r_real_ar = await client.post(
                f"/api/v1/studio/video-projects/{src_pid}/derive-aspect-ratios",
                headers=_csrf(csrf, idem=f"ar-{uuid4().hex}"),
                json={"target_aspect_ratios": ["16:9"], "mode": "crop_reframe"},
            )
            assert r_real_ar.status_code == 201, r_real_ar.text
            assert r_real_ar.json()["total_estimated_credits"] == dry_ar_credits
            ar_child_id = UUID(r_real_ar.json()["derived"][0]["project_id"])
            assert await _ledger_reserved_sum(factory, tid, ar_child_id) == dry_ar_credits

            # --- derive-locales dub_only (0-credit reused standard_gen clips, only dubbing_tts charged) ---
            snap_dub_only = await _db_counts(factory, tid)
            r_dry_dub = await client.post(
                f"/api/v1/studio/video-projects/{src_pid}/derive-locales",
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
            assert r_dry_dub.status_code == 200, r_dry_dub.text
            assert await _db_counts(factory, tid) == snap_dub_only
            assert r_dry_dub.json()["estimated_credits"] == 24  # 3 shots * 8 dubbing_tts

            # --- derive-aspect-ratios regenerate dry_run == live estimate ---
            snap_regen_ar = await _db_counts(factory, tid)
            r_dry_regen = await client.post(
                f"/api/v1/studio/video-projects/{src_pid}/derive-aspect-ratios",
                headers=_csrf(csrf),
                json={"target_aspect_ratios": ["16:9"], "mode": "regenerate", "dry_run": True},
            )
            assert r_dry_regen.status_code == 200, r_dry_regen.text
            assert await _db_counts(factory, tid) == snap_regen_ar
            dry_regen_credits = r_dry_regen.json()["total_estimated_credits"]
            assert dry_regen_credits == 399  # 3 * (5s * 25 cr/s + 8 dubbing_tts, no reused TTS)
            r_real_regen = await client.post(
                f"/api/v1/studio/video-projects/{src_pid}/derive-aspect-ratios",
                headers=_csrf(csrf, idem=f"arr-{uuid4().hex}"),
                json={"target_aspect_ratios": ["16:9"], "mode": "regenerate"},
            )
            assert r_real_regen.status_code == 201, r_real_regen.text
            assert r_real_regen.json()["total_estimated_credits"] == dry_regen_credits
    finally:
        await engine.dispose()


async def test_derive_locales_missing_price_spec_fails_instead_of_hardcoded_120(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    monkeypatch.setattr(settings, "studio_feature_avatar_dubbing", True)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    try:
        tid, _bid, _sub, sid, csrf = await _seed_and_login_tenant(
            app, factory, provider, label="w4f2nospec"
        )
        await _grant_credits(factory, tid)
        _av_id, vc_id = await _seed_talent(factory)
        src_pid = await _seed_completed_source_with_shot(
            factory, tid, tmp_path, shot_kind=ShotKind.STANDARD_GEN, voice_id=vc_id
        )

        # Build a registry whose v3 card lacks dubbing_tts_credits_per_shot.
        base_reg = load_sell_price_card_registry()
        v3 = base_reg.get_card("sell-provisional-v3")
        broken_v3 = SellPriceCard(
            version="sell-provisional-v3",
            effective_from=v3.effective_from,
            provisional=True,
            storyboard_credits=v3.storyboard_credits,
            tts_assembly_credits_per_shot=v3.tts_assembly_credits_per_shot,
            video_credits_per_request_second=v3.video_credits_per_request_second,
            allowed_aspect_ratios=v3.allowed_aspect_ratios,
            mcp_workflow_credits={},
            avatar_video_credits_per_request_second=v3.avatar_video_credits_per_request_second,
            lip_sync_credits_per_request_second=v3.lip_sync_credits_per_request_second,
            dubbing_tts_credits_per_shot=None,
            translation_credits_per_project_locale=v3.translation_credits_per_project_locale,
        )
        broken_reg = SellPriceCardRegistry(
            {"sell-provisional-v1": base_reg.get_card("sell-provisional-v1"), "sell-provisional-v3": broken_v3},
            default_version="sell-provisional-v1",
        )
        import app.domain.billing.sell_price_card as spc_mod

        monkeypatch.setattr(spc_mod, "get_default_sell_price_card_registry", lambda **_kw: broken_reg)

        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
            r = await client.post(
                f"/api/v1/studio/video-projects/{src_pid}/derive-locales",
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
            assert r.status_code == 422, r.text
            assert r.json()["code"] == "PRICE_SPEC_NOT_FOUND"
    finally:
        await engine.dispose()


async def test_regenerate_b9_avatar_lipsync_preserves_fields_card_parity_and_blocks_revoked_with_zero_ledger(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """R2: regenerate preserves all 8 B9 fields, uses v3 card, avoids default voice fallback, and blocks revoked rights at 0 ledger rows."""
    from app.domain.video.avatar_rights import TalentLicenseError

    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    monkeypatch.setattr(settings, "studio_feature_avatar_dubbing", True)
    monkeypatch.setattr(settings, "studio_feature_multi_aspect_ratio", True)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    monkeypatch.setattr(settings, "paid_calls_enabled", True)
    try:
        tid, _bid, _sub, sid, csrf = await _seed_and_login_tenant(
            app, factory, provider, label="w4f2r2"
        )
        await _grant_credits(factory, tid)
        av_id, vc_id = await _seed_talent(factory)
        now = datetime.now(UTC)

        # Seed completed parent WITHOUT brief.voice_id, containing 1 avatar+lip_sync shot (zh-CN/CN)
        proj = VideoProject.create(
            scene=SceneKey.FAST_MODE,
            title="R2 B9 Regen Parent",
            brief={
                "prompt": "R2",
                "aspect_ratio": "9:16",
                "duration_seconds": 15,
                "language": "zh-CN",
                "target_region": "CN",
            },
            now=now,
            fact_binding_mode=FactBindingMode.EXEMPT,
            target_duration_seconds=15,
            sell_price_card_version="sell-provisional-v3",
        )
        clip_dir = tmp_path / "tenants" / str(tid) / str(proj.id) / "clips"
        clip_dir.mkdir(parents=True, exist_ok=True)
        final_file = tmp_path / "tenants" / str(tid) / str(proj.id) / "final.mp4"
        final_file.write_bytes(b"fake-final")
        rel_final = str(final_file.relative_to(tmp_path))
        steps = tuple(
            s.__class__(
                key=s.key,
                label=s.label,
                gate_after=s.gate_after,
                status=VideoStepStatus.COMPLETED,
                output={"data": {"storage_path": rel_final, "duration_seconds": 5.0}}
                if s.key is StepKey.ASSEMBLE_FINAL
                else {"ok": True},
                error_code=None,
                error_message=None,
                started_at=now,
                finished_at=now,
            )
            for s in proj.steps
        )
        completed = proj.__class__(
            **{
                **{f: getattr(proj, f) for f in proj.__dataclass_fields__},
                "status": VideoProjectStatus.COMPLETED,
                "steps": steps,
            }
        )
        cf = clip_dir / "shot-1.mp4"
        cf.write_bytes(b"fake-clip")
        rel_clip = str(cf.relative_to(tmp_path))
        src_sid = uuid4()
        src_vid = uuid4()
        async with factory() as s, s.begin():
            with tenant_scope(tid):
                await VideoProjectRepository(s, tenant_id=tid).add(completed)
                s_repo = VideoShotRepository(s, tenant_id=tid)
                await s_repo.add_shot(
                    VideoShot(
                        id=src_sid,
                        project_id=proj.id,
                        position=1,
                        visual_prompt="Avatar shot",
                        voiceover_text="温和舒适",
                        caption_text="温和舒适",
                        duration_seconds=15,
                        transition_type=TransitionType.NONE,
                        transition_duration_seconds=0.0,
                        bound_fact_ids=(),
                        status=ShotStatus.SUCCEEDED,
                        current_version_id=None,
                        current_version_number=0,
                        invalidated_downstream=False,
                        created_at=now,
                        updated_at=now,
                        shot_kind=ShotKind.AVATAR_TALKING_HEAD,
                        avatar_asset_id=av_id,
                        avatar_owner_scope="platform",
                        voice_asset_id=vc_id,
                        voice_owner_scope="platform",
                        locale="zh-CN",
                        target_region="CN",
                        lip_sync_enabled=True,
                        clip_storage_path=rel_clip,
                    )
                )
                await s_repo.create_shot_version(
                    VideoShotVersion(
                        id=src_vid,
                        shot_id=src_sid,
                        project_id=proj.id,
                        version_number=1,
                        status=ShotStatus.SUCCEEDED,
                        prompt_snapshot="Avatar shot",
                        voiceover_snapshot="温和舒适",
                        caption_snapshot="温和舒适",
                        duration_seconds=15,
                        requested_provider_duration_seconds=15,
                        bound_fact_ids_snapshot=(),
                        model="fake-avatar-v1",
                        resolution="720p",
                        aspect_ratio="9:16",
                        seed=None,
                        consistency_mode="text_only",
                        degraded_fields=(),
                        input_digest="1" * 64,
                        idempotency_key=f"r2s-{uuid4().hex}",
                        keyframe_storage_path=None,
                        keyframe_sha256=None,
                        clip_storage_path=rel_clip,
                        clip_sha256="2" * 64,
                        clip_duration_seconds=15.0,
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
                        shot_kind=ShotKind.AVATAR_TALKING_HEAD,
                        avatar_asset_id=av_id,
                        avatar_owner_scope="platform",
                        voice_asset_id=vc_id,
                        voice_owner_scope="platform",
                        locale="zh-CN",
                        target_region="CN",
                        lip_sync_enabled=True,
                    )
                )
                await s_repo.update_shot(
                    proj.id, src_sid, values={"current_version_id": src_vid, "current_version_number": 1}
                )

        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
            # 1. dry_run uses v3 card and writes 0 rows
            snap = await _db_counts(factory, tid)
            r_dry = await client.post(
                f"/api/v1/studio/video-projects/{proj.id}/derive-aspect-ratios",
                headers=_csrf(csrf),
                json={"target_aspect_ratios": ["16:9"], "mode": "regenerate", "dry_run": True},
            )
            assert r_dry.status_code == 200, r_dry.text
            assert await _db_counts(factory, tid) == snap
            dry_body = r_dry.json()
            assert dry_body["price_card_version"] == "sell-provisional-v3"
            dry_credits = dry_body["total_estimated_credits"]

            # 2. real regenerate uses v3 card, no default voice fallback, preserves all 8 B9 fields
            r_real = await client.post(
                f"/api/v1/studio/video-projects/{proj.id}/derive-aspect-ratios",
                headers=_csrf(csrf, idem=f"r2-{uuid4().hex}"),
                json={"target_aspect_ratios": ["16:9"], "mode": "regenerate"},
            )
            assert r_real.status_code == 201, r_real.text
            real_body = r_real.json()
            assert real_body["price_card_version"] == "sell-provisional-v3"
            assert real_body["total_estimated_credits"] == dry_credits
            child_id = UUID(real_body["derived"][0]["project_id"])

        with tenant_scope(tid):
            async with factory() as s:
                child = await VideoProjectRepository(s, tenant_id=tid).get(child_id)
                assert child is not None
                assert child.sell_price_card_version == "sell-provisional-v3"
                assert "voice_id" not in child.brief
                child_shots = await VideoShotRepository(s, tenant_id=tid).list_shots(child_id)
                assert len(child_shots) == 1
                cs = child_shots[0]
                assert cs.shot_kind is ShotKind.AVATAR_TALKING_HEAD
                assert cs.avatar_asset_id == av_id
                assert cs.avatar_owner_scope == "platform"
                assert cs.voice_asset_id == vc_id
                assert cs.voice_owner_scope == "platform"
                assert cs.locale == "zh-CN"
                assert cs.target_region == "CN"
                assert cs.lip_sync_enabled is True
                assert cs.current_version_id is not None
                cv = await VideoShotRepository(s, tenant_id=tid).get_shot_version(cs.current_version_id)
                assert cv is not None
                assert cv.shot_kind is ShotKind.AVATAR_TALKING_HEAD
                assert cv.avatar_asset_id == av_id
                assert cv.voice_asset_id == vc_id
                assert cv.locale == "zh-CN"
                assert cv.target_region == "CN"
                assert cv.lip_sync_enabled is True

            # Execute child shot -> ledger reserve MUST equal dry_run estimate!
            executor = VideoShotExecutor(
                session_factory=factory,
                video_provider=_FakeVideoProvider(),  # type: ignore[arg-type]
                tts_provider=FakeDubbingTtsProvider(),  # type: ignore[arg-type]
                dubbing_tts_provider=FakeDubbingTtsProvider(),  # type: ignore[arg-type]
                avatar_provider=FakeAvatarProvider(),  # type: ignore[arg-type]
                default_voice_id="voice-warm-zh-1",
                intake=_FakeIntake(),  # type: ignore[arg-type]
                probe=_FakeProbe(),  # type: ignore[arg-type]
                assembler=_FakeAssembler(),  # type: ignore[arg-type]
                journal=DbVideoProjectStepJournal(factory, tenant_id=tid),
                output_root=tmp_path,
                budget_limits=BudgetLimits(max_video_seconds=120, max_paid_submits=30, max_credits=10000),
                requeue_on_poll_pending=False,
                tenant_id=tid,
            )
            ver = await executor.execute_shot_version(child_id, cv.id, tenant_id=tid)
            assert ver.status is ShotStatus.SUCCEEDED, f"{ver.error_code}: {ver.error_detail}"
            assert await _ledger_reserved_sum(factory, tid, child_id) == dry_credits

            # Auto-assemble already finalized the 1-shot 15s project with CN AI disclosure
            async with factory() as s:
                done_child = await VideoProjectRepository(s, tenant_id=tid).get(child_id)
                assert done_child is not None
                asm_step = next(st for st in done_child.steps if st.key is StepKey.ASSEMBLE_FINAL)
                assert isinstance(asm_step.output, dict)
                assert asm_step.output["data"]["ai_disclosure"]["target_region"] == "CN"
                assert asm_step.output["data"]["ai_disclosure"]["visible_badge_applied"] is True

        # 3. Revoke avatar license -> entry blocks 1:1 regenerate (dry_run & non-dry_run) with 0 children & 0 ledger
        async with factory() as s, s.begin():
            await s.execute(
                text("UPDATE platform_licensed_talent_assets SET rights_status = 'revoked' WHERE id = :id"),
                {"id": av_id},
            )
        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
            r_rev_dry = await client.post(
                f"/api/v1/studio/video-projects/{proj.id}/derive-aspect-ratios",
                headers=_csrf(csrf, idem=f"r2revdry-{uuid4().hex}"),
                json={"target_aspect_ratios": ["1:1"], "mode": "regenerate", "dry_run": True},
            )
            assert r_rev_dry.status_code == 422, r_rev_dry.text
            assert r_rev_dry.json()["code"] == "TALENT_LICENSE_NOT_AUTHORIZED"

            r_rev = await client.post(
                f"/api/v1/studio/video-projects/{proj.id}/derive-aspect-ratios",
                headers=_csrf(csrf, idem=f"r2rev-{uuid4().hex}"),
                json={"target_aspect_ratios": ["1:1"], "mode": "regenerate"},
            )
            assert r_rev.status_code == 422, r_rev.text
            assert r_rev.json()["code"] == "TALENT_LICENSE_NOT_AUTHORIZED"

            # Verify no 1:1 child project was created
            r_list = await client.get(
                f"/api/v1/studio/video-projects?parent_project_id={proj.id}"
            )
            assert r_list.status_code == 200
            ratios = {item["aspect_ratio"] for item in r_list.json()["items"]}
            assert "1:1" not in ratios

        # Verify worker execution & re-dispatch also block if a shot somehow reaches them
        with tenant_scope(tid):
            async with factory() as s:
                child_shots = await VideoShotRepository(s, tenant_id=tid).list_shots(child_id)
                assert len(child_shots) == 1
            async with factory() as s, s.begin():
                with pytest.raises(TalentLicenseError) as exc_disp:
                    await VideoShotService(s, tenant_id=tid).dispatch_shot_generation(
                        child_id, child_shots[0].id
                    )
                assert exc_disp.value.code == "TALENT_LICENSE_NOT_AUTHORIZED"
            async with factory() as s:
                rev_children = list(
                    await s.scalars(
                        text(
                            "SELECT id FROM video_projects "
                            "WHERE parent_project_id = :pid AND crop_anchor IS NOT NULL "
                            "AND brief->>'aspect_ratio' = '1:1'"
                        ),
                        {"pid": proj.id},
                    )
                )
            assert rev_children == []
    finally:
        await engine.dispose()


def test_standard_gen_estimate_identical_across_price_cards_v1_v2_v3() -> None:
    """Handoff comparison: pure standard_gen quotes match across v1, v2, and v3."""
    from app.application.studio_credits import estimate_studio_credits

    reg = load_sell_price_card_registry()
    for dur, shots, tier, expected in (
        (15, 3, "standard", 387),
        (30, 6, "high", 1374),
    ):
        totals = {}
        for ver in ("sell-provisional-v1", "sell-provisional-v2", "sell-provisional-v3"):
            res = estimate_studio_credits(
                target_duration_seconds=dur,
                aspect_ratio="9:16",
                shot_count=shots,
                quality_tier=tier,
                include_voiceover=True,
                price_card_version=ver,
            )
            totals[ver] = res.estimated_credits
            assert res.estimated_credits == expected
        assert len(set(totals.values())) == 1

    # aspect_reframe quote matches between v2 and v3 (v1 predates aspect_reframe)
    q_v2 = reg.quote_aspect_reframe(aspect_ratio="16:9", version="sell-provisional-v2")
    q_v3 = reg.quote_aspect_reframe(aspect_ratio="16:9", version="sell-provisional-v3")
    assert q_v2.credits == q_v3.credits == 20


async def test_estimate_scope_shots_single_avatar_lipsync_matches_actual_reserve(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """R6: scope='shots' quotes 1..12 shots without project duration sum/cap validation."""
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    monkeypatch.setattr(settings, "studio_feature_avatar_dubbing", True)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    monkeypatch.setattr(settings, "paid_calls_enabled", True)
    try:
        tid, _bid, _sub, sid, csrf = await _seed_and_login_tenant(
            app, factory, provider, label="w4f2r6est"
        )
        await _grant_credits(factory, tid)
        av_id, vc_id = await _seed_talent(factory)

        single_spec = [
            {"duration_seconds": 5, "shot_kind": "avatar_talking_head", "lip_sync_enabled": True}
        ]

        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)

            # Default scope='project' still enforces sum == target_duration_seconds
            r_proj = await client.post(
                "/api/v1/credits/estimate",
                headers=_csrf(csrf),
                json={
                    "target_duration_seconds": 15,
                    "aspect_ratio": "9:16",
                    "shot_count": 1,
                    "quality_tier": "standard",
                    "include_voiceover": True,
                    "shot_specs": single_spec,
                },
            )
            assert r_proj.status_code == 422, r_proj.text
            assert r_proj.json()["code"] == "SHOT_DURATION_SUM_MISMATCH"

            # scope='shots' requires shot_specs
            r_missing = await client.post(
                "/api/v1/credits/estimate",
                headers=_csrf(csrf),
                json={
                    "scope": "shots",
                    "target_duration_seconds": 15,
                    "aspect_ratio": "9:16",
                    "shot_count": 1,
                },
            )
            assert r_missing.status_code == 422, r_missing.text
            assert r_missing.json()["code"] == "SHOT_DURATION_INVALID"

            # scope='shots' keeps per-shot 1..15s and max 12 shots
            r_dur = await client.post(
                "/api/v1/credits/estimate",
                headers=_csrf(csrf),
                json={
                    "scope": "shots",
                    "target_duration_seconds": 15,
                    "aspect_ratio": "9:16",
                    "shot_count": 1,
                    "shot_specs": [{"duration_seconds": 16, "shot_kind": "standard_gen"}],
                },
            )
            assert r_dur.status_code == 422, r_dur.text

            r_cnt = await client.post(
                "/api/v1/credits/estimate",
                headers=_csrf(csrf),
                json={
                    "scope": "shots",
                    "target_duration_seconds": 15,
                    "aspect_ratio": "9:16",
                    "shot_count": 13,
                    "shot_specs": [{"duration_seconds": 1, "shot_kind": "standard_gen"}] * 13,
                },
            )
            assert r_cnt.status_code == 422, r_cnt.text

            # scope='shots' skips both sum==target_duration and 15s shot cap (6) up to 12 shots
            r_eight = await client.post(
                "/api/v1/credits/estimate",
                headers=_csrf(csrf),
                json={
                    "scope": "shots",
                    "target_duration_seconds": 15,
                    "aspect_ratio": "9:16",
                    "shot_count": 8,
                    "shot_specs": [{"duration_seconds": 5, "shot_kind": "standard_gen"}] * 8,
                },
            )
            assert r_eight.status_code == 200, r_eight.text

            # Single avatar 5s + lip_sync estimate via scope='shots'
            r_est = await client.post(
                "/api/v1/credits/estimate",
                headers=_csrf(csrf),
                json={
                    "scope": "shots",
                    "target_duration_seconds": 15,
                    "aspect_ratio": "9:16",
                    "shot_count": 1,
                    "quality_tier": "standard",
                    "include_voiceover": True,
                    "shot_specs": single_spec,
                },
            )
            assert r_est.status_code == 200, r_est.text
            est_body = r_est.json()
            assert est_body["price_card_version"] == "sell-provisional-v3"
            assert est_body["provisional"] is True
            # 5s avatar_talking_head (200) + 5s lip_sync (100) + dubbing_tts (8) = 308
            assert est_body["estimated_credits"] == 308
            assert sum(b["credits"] for b in est_body["breakdown"]) == 308

            # Execute that single shot and verify actual reserve_sell total matches estimate
            r_p = await client.post(
                "/api/v1/studio/video-projects",
                headers=_csrf(csrf, idem=f"r6p-{uuid4().hex}"),
                json={
                    "title": "R6 Single Shot Parity",
                    "target_duration_seconds": 15,
                    "aspect_ratio": "9:16",
                    "fast_mode": True,
                },
            )
            assert r_p.status_code == 201, r_p.text
            pid = UUID(r_p.json()["id"])

            r_s = await client.post(
                f"/api/v1/video-projects/{pid}/shots",
                headers=_csrf(csrf),
                json={
                    "visual_prompt": "Single avatar shot",
                    "voiceover_text": "温和舒适",
                    "duration_seconds": 5,
                    "shot_kind": "avatar_talking_head",
                    "lip_sync_enabled": True,
                    "avatar_asset_id": str(av_id),
                    "avatar_owner_scope": "platform",
                    "voice_asset_id": str(vc_id),
                    "voice_owner_scope": "platform",
                    "locale": "zh-CN",
                    "target_region": "CN",
                },
            )
            assert r_s.status_code == 201, r_s.text

        with tenant_scope(tid):
            async with factory() as s, s.begin():
                plan = await VideoShotService(
                    s, tenant_id=tid
                ).dispatch_generate_all_shots_with_queue(pid, enqueue_overflow=False)
            executor = VideoShotExecutor(
                session_factory=factory,
                video_provider=_FakeVideoProvider(),  # type: ignore[arg-type]
                tts_provider=FakeDubbingTtsProvider(),  # type: ignore[arg-type]
                dubbing_tts_provider=FakeDubbingTtsProvider(),  # type: ignore[arg-type]
                avatar_provider=FakeAvatarProvider(),  # type: ignore[arg-type]
                default_voice_id="voice-warm-zh-1",
                intake=_FakeIntake(),  # type: ignore[arg-type]
                probe=_FakeProbe(),  # type: ignore[arg-type]
                assembler=_FakeAssembler(),  # type: ignore[arg-type]
                journal=DbVideoProjectStepJournal(factory, tenant_id=tid),
                output_root=tmp_path,
                budget_limits=BudgetLimits(max_video_seconds=120, max_paid_submits=30, max_credits=10000),
                requeue_on_poll_pending=False,
                tenant_id=tid,
            )
            assert len(plan.dispatched) == 1
            ver = await executor.execute_shot_version(pid, plan.dispatched[0].version.id, tenant_id=tid)
            assert ver.status is ShotStatus.SUCCEEDED, f"{ver.error_code}: {ver.error_detail}"

        actual_reserved = await _ledger_reserved_sum(factory, tid, pid)
        assert actual_reserved == est_body["estimated_credits"] == 308
    finally:
        await engine.dispose()

