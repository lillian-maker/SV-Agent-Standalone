"""TDD HTTP-level integration tests for W4-FIX3 (W4-ACC-001 through W4-ACC-004).

Covers:
- W4-ACC-001 [BLOCKER]: Cross-tenant fact translation confirm/reject/lock & generate/list isolation.
- W4-ACC-002 [BLOCKER]: No default voice fallback on avatar/lip-sync/multilingual shots (entry + executor).
- W4-ACC-003 [MAJOR]: MCP & derive_locales service-layer require mandatory voice_asset_id/avatar_asset_id.
- W4-ACC-004 [MAJOR]: derive-aspect-ratios entry blocks revoked licenses (regenerate) & disabled regions (both modes).
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text

from app.adapters.db.avatar_dubbing_models import (
    ProductFactTranslationRecord,
    TalentLicenseAuditEventRecord,
)
from app.adapters.db.points_ledger_models import PointsLedgerEntryRecord
from app.adapters.db.repositories import ProductRepository
from app.adapters.db.tenant_guard import tenant_scope
from app.adapters.db.video_project_models import (
    VideoProjectOutboxEventRecord,
    VideoProjectSubmitAttemptRecord,
)
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.db.video_shot_repository import VideoShotRepository
from app.adapters.mcp.store_registry import FakeStoreKeyRegistryService
from app.adapters.mcp.workflows import get_workflow_by_slug
from app.adapters.providers.fake_avatar import FakeAvatarProvider
from app.application.multilingual_dubbing import (
    MultilingualDubbingService,
    compute_source_claim_sha256,
)
from app.application.talent_rights import (
    review_or_revoke_talent_asset,
    upsert_platform_talent_asset,
)
from app.application.video_project_executor import StepBlocked
from app.application.video_project_journal import DbVideoProjectStepJournal
from app.application.video_shot_executor import VideoShotExecutor
from app.domain.identity.web_session import WEB_SESSION_COOKIE_NAME
from app.domain.products.entities import (
    FactStatus,
    ProductFact,
    ProductSnapshot,
    ProductSource,
    SourceType,
)
from app.domain.video.avatar_rights import TalentLicenseError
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
from app.ports.tts_provider import TtsRequest, TtsResult
from app.ports.video_provider import VideoSubmission, VideoTaskStatus
from app.settings import settings
from tests.integration.api.test_studio_b3_features import (
    HTTPS_ORIGIN,
    _csrf,
    _seed_and_login_tenant,
    _setup_committed_app,
)


def _rpc(method: str, params: dict[str, Any] | None = None, req_id: int = 1) -> dict[str, Any]:
    payload: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
    if params is not None:
        payload["params"] = params
    return payload


class _CountingVideoProvider:
    provider_label = "fake-video"

    def __init__(self) -> None:
        self.calls = 0

    async def submit(self, req: Any) -> VideoSubmission:
        self.calls += 1
        return VideoSubmission(
            provider="fake-video",
            model=req.model,
            task_id=f"vid-{uuid4().hex[:8]}",
            state=VideoTaskState.RUNNING,
        )

    async def get_status(self, sub: VideoSubmission) -> VideoTaskStatus:
        return VideoTaskStatus(
            task_id=sub.task_id,
            state=VideoTaskState.SUCCEEDED,
            output_url="https://example.invalid/clip.mp4",
        )


class _CountingTtsProvider:
    provider_label = "fake-tts"

    def __init__(self) -> None:
        self.calls: list[TtsRequest] = []

    async def synthesize(self, req: TtsRequest) -> TtsResult:
        self.calls.append(req)
        return TtsResult(
            model=req.model,
            audio=b"ID3fakeaudio",
            mime_type="audio/mpeg",
            duration_seconds=2.0,
        )


class _DummyIntake:
    async def download(self, _url: str, destination_dir: Path) -> DownloadedMedia:
        destination_dir.mkdir(parents=True, exist_ok=True)
        p = destination_dir / "dl.mp4"
        p.write_bytes(b"fake")
        return DownloadedMedia(path=p, sha256="a" * 64, size_bytes=4, mime_type="video/mp4")


class _DummyProbe:
    async def probe(self, _media: DownloadedMedia) -> MediaProbeResult:
        return MediaProbeResult(
            duration_seconds=5.0, width=720, height=1280, video_codec="h264", has_audio=True
        )

    async def probe_audio(self, _media: DownloadedMedia) -> MediaProbeResult:
        return MediaProbeResult(
            duration_seconds=2.0, width=None, height=None, video_codec=None, has_audio=True
        )


class _DummyAssembler:
    async def compose(self, req: Any) -> MediaAssemblyResult:
        req.output_path.parent.mkdir(parents=True, exist_ok=True)
        req.output_path.write_bytes(b"fake-final")
        return MediaAssemblyResult(
            path=req.output_path,
            sha256="b" * 64,
            size_bytes=10,
            duration_seconds=15.0,
            width=req.width,
            height=req.height,
            video_codec="h264",
            has_audio=True,
        )


async def _grant_credits(factory: Any, tenant_id: UUID, amount: int = 100000) -> None:
    now = datetime.now(UTC)
    async with factory() as s, s.begin():
        await s.execute(
            text(
                "INSERT INTO tenant_points_accounts (tenant_id, synthetic_credit_limit, updated_at) "
                "VALUES (:tid, :amt, :now) "
                "ON CONFLICT (tenant_id) DO UPDATE SET synthetic_credit_limit = :amt"
            ),
            {"tid": tenant_id, "amt": amount, "now": now},
        )


async def _seed_talent_assets(
    factory: Any, *, regions: list[str] | None = None
) -> tuple[UUID, UUID]:
    sfx = uuid4().hex[:6]
    allowed_regions = regions or ["CN", "US"]
    async with factory() as s, s.begin():
        av = await upsert_platform_talent_asset(
            s,
            asset_code=f"w4f3-av-{sfx}",
            subject_type="avatar_likeness",
            source_kind="platform_stock_licensed",
            provider_catalog_ref=f"fake-w4f3-av-{sfx}",
            display_label="W4FIX3 Avatar",
            supported_locales=["zh-CN", "en-US"],
            allowed_shot_kinds=["avatar_talking_head", "product_holding_live"],
            allowed_regions=allowed_regions,
            rights_status="authorized",
            review_status="approved",
            actor_age_verified_adult=True,
            actor_id="ops",
        )
        vc = await upsert_platform_talent_asset(
            s,
            asset_code=f"w4f3-vc-{sfx}",
            subject_type="voice",
            source_kind="platform_stock_licensed",
            provider_catalog_ref=f"fake-w4f3-vc-{sfx}",
            display_label="W4FIX3 Voice",
            supported_locales=["zh-CN", "en-US"],
            allowed_shot_kinds=["standard_gen", "avatar_talking_head", "product_holding_live"],
            allowed_regions=allowed_regions,
            rights_status="authorized",
            review_status="approved",
            actor_age_verified_adult=True,
            actor_id="ops",
        )
    return av.id, vc.id


async def _seed_product_with_confirmed_fact(
    factory: Any,
    tenant_id: UUID,
    *,
    title: str,
    claim: str,
) -> tuple[UUID, UUID, UUID]:
    now = datetime.now(UTC)
    with tenant_scope(tenant_id):
        async with factory() as s, s.begin():
            repo = ProductRepository(s, tenant_id=tenant_id)
            src = ProductSource.create(
                id=uuid4(),
                source_type=SourceType.MANUAL,
                raw_payload={"title": title},
            )
            await repo.add_source(src)
            snap = ProductSnapshot.create(
                id=uuid4(),
                source_id=src.id,
                title=title,
                description=title,
                category_path=("home",),
                images=(),
                created_at=now,
            )
            await repo.add_snapshot(snap)
            fact = ProductFact.create(
                id=uuid4(),
                snapshot_id=snap.id,
                claim_type="feature",
                claim=claim,
                value={"ok": True},
                evidence_kind="source_field",
                evidence_locator="box",
                evidence_excerpt=claim,
                confidence="0.99",
                status=FactStatus.CONFIRMED,
                updated_at=now,
            )
            await repo.add_fact(fact)
    return src.id, snap.id, fact.id


def _clone_project(proj: VideoProject, **updates: Any) -> VideoProject:
    return proj.__class__(
        **{**{f: getattr(proj, f) for f in proj.__dataclass_fields__}, **updates}
    )


async def _seed_completed_project(
    factory: Any,
    tenant_id: UUID,
    tmp_path: Path,
    *,
    title: str,
    target_region: str = "CN",
    locale: str = "zh-CN",
    shot_kind: ShotKind = ShotKind.STANDARD_GEN,
    avatar_asset_id: UUID | None = None,
    voice_asset_id: UUID | None = None,
    lip_sync_enabled: bool = False,
) -> tuple[UUID, UUID]:
    now = datetime.now(UTC)
    proj = VideoProject.create(
        scene=SceneKey.FAST_MODE,
        title=title,
        brief={
            "prompt": title,
            "aspect_ratio": "9:16",
            "duration_seconds": 15,
            "language": locale,
            "target_region": target_region,
        },
        now=now,
        fact_binding_mode=FactBindingMode.EXEMPT,
        target_duration_seconds=15,
        sell_price_card_version="sell-provisional-v3",
    )
    proj_dir = tmp_path / "tenants" / str(tenant_id) / str(proj.id)
    clip_dir = proj_dir / "clips"
    clip_dir.mkdir(parents=True, exist_ok=True)
    clip_file = clip_dir / "shot-1.mp4"
    clip_file.write_bytes(b"fake-mp4-bytes")
    rel_clip = str(clip_file.relative_to(tmp_path))
    final_file = proj_dir / "final.mp4"
    final_file.write_bytes(b"fake-final-bytes")
    rel_final = str(final_file.relative_to(tmp_path))

    steps = tuple(
        st.__class__(
            key=st.key,
            label=st.label,
            gate_after=st.gate_after,
            status=VideoStepStatus.COMPLETED,
            output=(
                {"data": {"storage_path": rel_final, "duration_seconds": 15.0}}
                if st.key is StepKey.ASSEMBLE_FINAL
                else {"ok": True}
            ),
            error_code=None,
            error_message=None,
            started_at=now,
            finished_at=now,
        )
        for st in proj.steps
    )
    completed = _clone_project(
        proj,
        status=VideoProjectStatus.COMPLETED,
        current_step_index=len(steps),
        steps=steps,
    )
    shot_id = uuid4()
    ver_id = uuid4()
    shot = VideoShot(
        id=shot_id,
        project_id=proj.id,
        position=1,
        visual_prompt="Presenter shows bottle",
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
        clip_storage_path=rel_clip,
        shot_kind=shot_kind,
        avatar_asset_id=avatar_asset_id,
        avatar_owner_scope="platform" if avatar_asset_id else None,
        voice_asset_id=voice_asset_id,
        voice_owner_scope="platform" if voice_asset_id else None,
        locale=locale,
        target_region=target_region,
        lip_sync_enabled=lip_sync_enabled,
    )
    ver = VideoShotVersion(
        id=ver_id,
        shot_id=shot_id,
        project_id=proj.id,
        version_number=1,
        status=ShotStatus.SUCCEEDED,
        prompt_snapshot=shot.visual_prompt,
        voiceover_snapshot=shot.voiceover_text,
        caption_snapshot=shot.caption_text,
        duration_seconds=15,
        requested_provider_duration_seconds=15,
        bound_fact_ids_snapshot=(),
        model="fake-avatar-v1" if shot_kind is not ShotKind.STANDARD_GEN else "fake-video-v1",
        resolution="720p",
        aspect_ratio="9:16",
        seed=None,
        consistency_mode="text_only",
        degraded_fields=(),
        input_digest="c" * 64,
        idempotency_key=f"w4f3-src-{uuid4().hex}",
        keyframe_storage_path=None,
        keyframe_sha256=None,
        clip_storage_path=rel_clip,
        clip_sha256="d" * 64,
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
        shot_kind=shot_kind,
        avatar_asset_id=avatar_asset_id,
        avatar_owner_scope="platform" if avatar_asset_id else None,
        voice_asset_id=voice_asset_id,
        voice_owner_scope="platform" if voice_asset_id else None,
        locale=locale,
        target_region=target_region,
        lip_sync_enabled=lip_sync_enabled,
    )
    with tenant_scope(tenant_id):
        async with factory() as s, s.begin():
            await VideoProjectRepository(s, tenant_id=tenant_id).add(completed)
            s_repo = VideoShotRepository(s, tenant_id=tenant_id)
            await s_repo.add_shot(shot)
            await s_repo.create_shot_version(ver)
            await s_repo.update_shot(
                proj.id, shot_id, values={"current_version_id": ver_id, "current_version_number": 1}
            )
    return proj.id, shot_id


async def _count_ledger(factory: Any, tenant_id: UUID, project_id: UUID | None = None) -> int:
    async with factory() as s:
        conds = [PointsLedgerEntryRecord.tenant_id == tenant_id]
        if project_id is not None:
            conds.append(PointsLedgerEntryRecord.project_id == project_id)
        return int(
            await s.scalar(select(func.count(PointsLedgerEntryRecord.id)).where(*conds)) or 0
        )


async def test_w4_acc_001_cross_tenant_fact_translation_confirm_reject_lock_blocked_404(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    monkeypatch.setattr(settings, "studio_feature_avatar_dubbing", True)
    monkeypatch.setattr(settings, "paid_calls_enabled", True)
    try:
        tid_a, _ba, _suba, sid_a, csrf_a = await _seed_and_login_tenant(
            app, factory, provider, label="w4f3-a"
        )
        tid_b, _bb, _subb, sid_b, csrf_b = await _seed_and_login_tenant(
            app, factory, provider, label="w4f3-b"
        )
        await _grant_credits(factory, tid_a)
        await _grant_credits(factory, tid_b)

        prod_a, _snap_a, _fact_a = await _seed_product_with_confirmed_fact(
            factory, tid_a, title="Tenant A Mug", claim="24小时保温"
        )
        prod_b, snap_b, fact_b = await _seed_product_with_confirmed_fact(
            factory, tid_b, title="Tenant B Bottle", claim="轻量便携随行"
        )

        # Seed Tenant B's proposed translation row (v1) + a Tenant B project
        b_trans_id = uuid4()
        now = datetime.now(UTC)
        proj_b = VideoProject.create(
            scene=SceneKey.FAST_MODE,
            title="Tenant B Project",
            brief={"prompt": "b", "aspect_ratio": "9:16", "duration_seconds": 15},
            now=now,
            fact_binding_mode=FactBindingMode.EXEMPT,
            target_duration_seconds=15,
        )
        async with factory() as s, s.begin():
            s.add(
                ProductFactTranslationRecord(
                    id=b_trans_id,
                    fact_id=fact_b,
                    snapshot_id=snap_b,
                    locale="en-US",
                    version=1,
                    source_claim_sha256=compute_source_claim_sha256("轻量便携随行"),
                    translated_claim="Lightweight portable tumbler",
                    status="proposed",
                    origin="machine_draft",
                    translated_by="provider:fake-translation",
                    confirmed_by=None,
                    confirmed_at=None,
                    created_at=now,
                )
            )
            with tenant_scope(tid_b):
                await VideoProjectRepository(s, tenant_id=tid_b).add(proj_b)

        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client_a:
            client_a.cookies.set(WEB_SESSION_COOKIE_NAME, sid_a)

            # 1. Tenant A using own prod_a + Tenant B's b_trans_id across confirm/reject/lock -> 404
            for decision in ("confirm", "reject", "lock"):
                resp = await client_a.post(
                    f"/api/v1/products/{prod_a}/fact-translations/{b_trans_id}/confirm",
                    headers=_csrf(csrf_a, idem=f"cross-{decision}-{uuid4().hex}"),
                    json={
                        "decision": decision,
                        "translated_claim": "INJECTED BY TENANT A",
                        "target_region": "US",
                    },
                )
                assert resp.status_code == 404, f"{decision}: {resp.status_code} {resp.text}"
                assert resp.json()["code"] == "FACT_TRANSLATION_NOT_FOUND"

            # 2. Tenant A using Tenant B's prod_b + b_trans_id -> 404 (no existence oracle)
            resp_b_prod = await client_a.post(
                f"/api/v1/products/{prod_b}/fact-translations/{b_trans_id}/confirm",
                headers=_csrf(csrf_a, idem=f"cross-bprod-{uuid4().hex}"),
                json={
                    "decision": "confirm",
                    "translated_claim": "INJECTED BY TENANT A",
                    "target_region": "US",
                },
            )
            assert resp_b_prod.status_code == 404, resp_b_prod.text
            assert resp_b_prod.json()["code"] == "FACT_TRANSLATION_NOT_FOUND"

            # 3. Tenant A listing Tenant B's product translations -> empty
            r_list = await client_a.get(f"/api/v1/products/{prod_b}/fact-translations")
            assert r_list.status_code == 200, r_list.text
            assert r_list.json()["items"] == []

            # 4. Tenant A generating translation pointing at Tenant B's project_id -> 404, 0 ledger
            r_gen = await client_a.post(
                f"/api/v1/products/{prod_a}/fact-translations/generate",
                headers=_csrf(csrf_a, idem=f"cross-gen-{uuid4().hex}"),
                json={
                    "target_locale": "en-US",
                    "target_region": "US",
                    "project_id": str(proj_b.id),
                },
            )
            assert r_gen.status_code == 404, r_gen.text
            assert r_gen.json()["code"] == "VIDEO_PROJECT_NOT_FOUND"
            assert await _count_ledger(factory, tid_a) == 0

        # Verify Tenant B's translation table is completely untouched (still 1 row, status=proposed)
        async with factory() as s:
            rows = list(
                await s.scalars(
                    select(ProductFactTranslationRecord).where(
                        ProductFactTranslationRecord.fact_id == fact_b
                    )
                )
            )
            assert len(rows) == 1
            assert rows[0].status == "proposed"
            assert "INJECTED" not in rows[0].translated_claim

        # Legitimate Tenant B can still confirm its own translation
        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client_b:
            client_b.cookies.set(WEB_SESSION_COOKIE_NAME, sid_b)
            r_ok = await client_b.post(
                f"/api/v1/products/{prod_b}/fact-translations/{b_trans_id}/confirm",
                headers=_csrf(csrf_b, idem=f"own-confirm-{uuid4().hex}"),
                json={"decision": "confirm", "target_region": "US"},
            )
            assert r_ok.status_code == 200, r_ok.text
            assert r_ok.json()["version"] == 2
            assert r_ok.json()["status"] == "confirmed"
    finally:
        await engine.dispose()


async def test_w4_acc_002_no_default_voice_fallback_on_avatar_lipsync_or_multilingual_shots(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    monkeypatch.setattr(settings, "studio_feature_avatar_dubbing", True)
    monkeypatch.setattr(settings, "mcp_fake_store_registry_enabled", True)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    monkeypatch.setattr(settings, "paid_calls_enabled", True)
    try:
        tid, _bid, _sub, sid, csrf = await _seed_and_login_tenant(
            app, factory, provider, label="w4f3-002"
        )
        await _grant_credits(factory, tid)
        av_id, _vc_id = await _seed_talent_assets(factory)
        now = datetime.now(UTC)

        # Create a multilingual_dub child project directly for shot entry/executor checks
        ml_proj = VideoProject.create(
            scene=SceneKey.FAST_MODE,
            title="ML Child",
            brief={
                "prompt": "ml",
                "aspect_ratio": "9:16",
                "duration_seconds": 15,
                "language": "zh-CN",
                "source_locale": "en-US",
                "target_region": "CN",
                "derivation_kind": "multilingual_dub",
                "voice_id": "brief-voice-should-not-be-used",
            },
            now=now,
            fact_binding_mode=FactBindingMode.EXEMPT,
            target_duration_seconds=15,
            sell_price_card_version="sell-provisional-v3",
            derivation_kind="multilingual_dub",
        )
        with tenant_scope(tid):
            async with factory() as s, s.begin():
                await VideoProjectRepository(s, tenant_id=tid).add(ml_proj)

        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
            r_p = await client.post(
                "/api/v1/studio/video-projects",
                headers=_csrf(csrf, idem=f"p002-{uuid4().hex}"),
                json={
                    "title": "W4-ACC-002 Entry Test",
                    "target_duration_seconds": 15,
                    "aspect_ratio": "9:16",
                    "fast_mode": True,
                },
            )
            assert r_p.status_code == 201, r_p.text
            pid = UUID(r_p.json()["id"])

            # Entry rejects zh-CN avatar_talking_head / product_holding_live / lip_sync without voice_asset_id
            for payload in (
                {
                    "visual_prompt": "Avatar host",
                    "voiceover_text": "温和舒适",
                    "duration_seconds": 5,
                    "shot_kind": "avatar_talking_head",
                    "avatar_asset_id": str(av_id),
                    "avatar_owner_scope": "platform",
                    "locale": "zh-CN",
                    "target_region": "CN",
                },
                {
                    "visual_prompt": "Holding live",
                    "voiceover_text": "温和舒适",
                    "duration_seconds": 5,
                    "shot_kind": "product_holding_live",
                    "avatar_asset_id": str(av_id),
                    "avatar_owner_scope": "platform",
                    "locale": "zh-CN",
                    "target_region": "CN",
                },
                {
                    "visual_prompt": "Standard lip-sync",
                    "voiceover_text": "温和舒适",
                    "duration_seconds": 5,
                    "shot_kind": "standard_gen",
                    "lip_sync_enabled": True,
                    "locale": "zh-CN",
                    "target_region": "CN",
                },
            ):
                r_bad = await client.post(
                    f"/api/v1/video-projects/{pid}/shots",
                    headers=_csrf(csrf),
                    json=payload,
                )
                assert r_bad.status_code == 422, f"{payload}: {r_bad.status_code} {r_bad.text}"
                assert r_bad.json()["code"] == "TALENT_LICENSE_NOT_FOUND"

            # Entry rejects zh-CN standard_gen shot inside multilingual_dub child without voice_asset_id
            r_ml_bad = await client.post(
                f"/api/v1/video-projects/{ml_proj.id}/shots",
                headers=_csrf(csrf),
                json={
                    "visual_prompt": "ML shot no voice",
                    "voiceover_text": "温和舒适",
                    "duration_seconds": 5,
                    "shot_kind": "standard_gen",
                    "locale": "zh-CN",
                    "target_region": "CN",
                },
            )
            assert r_ml_bad.status_code == 422, r_ml_bad.text
            assert r_ml_bad.json()["code"] == "TALENT_LICENSE_NOT_FOUND"

            # Regression: pure standard_gen zh-CN without lip_sync still allowed
            r_std = await client.post(
                f"/api/v1/video-projects/{pid}/shots",
                headers=_csrf(csrf),
                json={
                    "visual_prompt": "Pure standard shot",
                    "voiceover_text": "温和舒适",
                    "duration_seconds": 5,
                    "shot_kind": "standard_gen",
                    "locale": "zh-CN",
                },
            )
            assert r_std.status_code == 201, r_std.text
            std_shot_id = r_std.json()["id"]

            # PATCH switching pure standard_gen to lip_sync or avatar without voice_asset_id -> 422
            for patch_body in (
                {"lip_sync_enabled": True, "target_region": "CN"},
                {
                    "shot_kind": "avatar_talking_head",
                    "avatar_asset_id": str(av_id),
                    "avatar_owner_scope": "platform",
                    "target_region": "CN",
                },
            ):
                r_patch = await client.patch(
                    f"/api/v1/video-projects/{pid}/shots/{std_shot_id}",
                    headers=_csrf(csrf),
                    json=patch_body,
                )
                assert r_patch.status_code == 422, f"{patch_body}: {r_patch.status_code} {r_patch.text}"
                assert r_patch.json()["code"] == "TALENT_LICENSE_NOT_FOUND"

            assert await _count_ledger(factory, tid, pid) == 0
            assert await _count_ledger(factory, tid, ml_proj.id) == 0

        # Executor double-guard checks (bypass entry, set brief.voice_id + default_voice_id)
        tts_spy = _CountingTtsProvider()
        dub_spy = _CountingTtsProvider()
        av_spy = FakeAvatarProvider()
        vid_spy = _CountingVideoProvider()
        executor = VideoShotExecutor(
            session_factory=factory,
            video_provider=vid_spy,  # type: ignore[arg-type]
            tts_provider=tts_spy,  # type: ignore[arg-type]
            dubbing_tts_provider=dub_spy,  # type: ignore[arg-type]
            avatar_provider=av_spy,  # type: ignore[arg-type]
            default_voice_id="5mZxJZhSmJTjL7GoYfYI",
            intake=_DummyIntake(),  # type: ignore[arg-type]
            probe=_DummyProbe(),  # type: ignore[arg-type]
            assembler=_DummyAssembler(),  # type: ignore[arg-type]
            journal=DbVideoProjectStepJournal(factory, tenant_id=tid),
            output_root=tmp_path,
            budget_limits=BudgetLimits(max_video_seconds=120, max_paid_submits=30, max_credits=10000),
            requeue_on_poll_pending=False,
            tenant_id=tid,
        )

        # Build a standard project with brief.voice_id for direct executor calls
        std_proj = VideoProject.create(
            scene=SceneKey.FAST_MODE,
            title="Direct Exec Std",
            brief={
                "prompt": "std",
                "aspect_ratio": "9:16",
                "duration_seconds": 15,
                "language": "zh-CN",
                "target_region": "CN",
                "voice_id": "brief-voice-1",
            },
            now=now,
            fact_binding_mode=FactBindingMode.EXEMPT,
            target_duration_seconds=15,
            sell_price_card_version="sell-provisional-v3",
        )
        with tenant_scope(tid):
            async with factory() as s, s.begin():
                await VideoProjectRepository(s, tenant_id=tid).add(std_proj)

        for idx, (label, target_proj, sk, ls) in enumerate(
            (
                ("avatar_zh_no_voice", std_proj, ShotKind.AVATAR_TALKING_HEAD, False),
                ("lipsync_zh_no_voice", std_proj, ShotKind.STANDARD_GEN, True),
                ("ml_child_zh_no_voice", ml_proj, ShotKind.STANDARD_GEN, False),
            ),
            start=1,
        ):
            sid_x = uuid4()
            vid_x = uuid4()
            sh_x = VideoShot(
                id=sid_x,
                project_id=target_proj.id,
                position=idx,
                visual_prompt="Bypass test",
                voiceover_text="温和舒适",
                caption_text="温和舒适",
                duration_seconds=5,
                transition_type=TransitionType.NONE,
                transition_duration_seconds=0.0,
                bound_fact_ids=(),
                status=ShotStatus.PENDING,
                current_version_id=None,
                current_version_number=0,
                invalidated_downstream=False,
                created_at=now,
                updated_at=now,
                shot_kind=sk,
                avatar_asset_id=av_id if sk is not ShotKind.STANDARD_GEN else None,
                avatar_owner_scope="platform" if sk is not ShotKind.STANDARD_GEN else None,
                voice_asset_id=None,
                voice_owner_scope=None,
                locale="zh-CN",
                target_region="CN",
                lip_sync_enabled=ls,
            )
            ver_x = VideoShotVersion(
                id=vid_x,
                shot_id=sid_x,
                project_id=target_proj.id,
                version_number=1,
                status=ShotStatus.PENDING,
                prompt_snapshot=sh_x.visual_prompt,
                voiceover_snapshot=sh_x.voiceover_text,
                caption_snapshot=sh_x.caption_text,
                duration_seconds=5,
                requested_provider_duration_seconds=5,
                bound_fact_ids_snapshot=(),
                model="fake-avatar-v1" if sk is not ShotKind.STANDARD_GEN else "fake-video-v1",
                resolution="720p",
                aspect_ratio="9:16",
                seed=None,
                consistency_mode="text_only",
                degraded_fields=(),
                input_digest="e" * 64,
                idempotency_key=f"w4f3-byp-{label}-{uuid4().hex}",
                keyframe_storage_path=None,
                keyframe_sha256=None,
                clip_storage_path=None,
                clip_sha256=None,
                clip_duration_seconds=None,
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
                shot_kind=sk,
                avatar_asset_id=av_id if sk is not ShotKind.STANDARD_GEN else None,
                avatar_owner_scope="platform" if sk is not ShotKind.STANDARD_GEN else None,
                voice_asset_id=None,
                voice_owner_scope=None,
                locale="zh-CN",
                target_region="CN",
                lip_sync_enabled=ls,
            )
            with tenant_scope(tid):
                async with factory() as s, s.begin():
                    sr = VideoShotRepository(s, tenant_id=tid)
                    await sr.add_shot(sh_x)
                    await sr.create_shot_version(ver_x)
                    await sr.update_shot(
                        target_proj.id, sid_x, values={"current_version_id": vid_x, "current_version_number": 1}
                    )
                with pytest.raises(StepBlocked) as exc_pre:
                    await executor._run_zero_cost_preflight(
                        project=target_proj,
                        shot=sh_x,
                        version=ver_x,
                        needs_video=True,
                        needs_tts=True,
                        tenant_id=tid,
                    )
                assert exc_pre.value.code == "TALENT_LICENSE_NOT_FOUND", label

                with pytest.raises(StepBlocked) as exc_tts:
                    await executor._execute_shot_tts(
                        project=target_proj,
                        shot=sh_x,
                        version=ver_x,
                        limits=BudgetLimits(max_credits=10000),
                        shot_dir=tmp_path / label,
                        tenant_id=tid,
                    )
                assert exc_tts.value.code == "TALENT_LICENSE_NOT_FOUND", label

        assert len(tts_spy.calls) == 0
        assert len(dub_spy.calls) == 0
        assert len(av_spy.submit_calls) == 0
        assert vid_spy.calls == 0
        assert await _count_ledger(factory, tid, std_proj.id) == 0
        assert await _count_ledger(factory, tid, ml_proj.id) == 0

        # Regression: pure standard_gen zh-CN still works with default_voice_id
        pure_sid = uuid4()
        pure_vid = uuid4()
        pure_sh = VideoShot(
            id=pure_sid,
            project_id=std_proj.id,
            position=9,
            visual_prompt="Pure std",
            voiceover_text="温和舒适",
            caption_text="温和舒适",
            duration_seconds=5,
            transition_type=TransitionType.NONE,
            transition_duration_seconds=0.0,
            bound_fact_ids=(),
            status=ShotStatus.PENDING,
            current_version_id=None,
            current_version_number=0,
            invalidated_downstream=False,
            created_at=now,
            updated_at=now,
            shot_kind=ShotKind.STANDARD_GEN,
            voice_asset_id=None,
            locale="zh-CN",
            target_region=None,
            lip_sync_enabled=False,
        )
        pure_ver = VideoShotVersion(
            id=pure_vid,
            shot_id=pure_sid,
            project_id=std_proj.id,
            version_number=1,
            status=ShotStatus.PENDING,
            prompt_snapshot="Pure std",
            voiceover_snapshot="温和舒适",
            caption_snapshot="温和舒适",
            duration_seconds=5,
            requested_provider_duration_seconds=5,
            bound_fact_ids_snapshot=(),
            model="fake-video-v1",
            resolution="720p",
            aspect_ratio="9:16",
            seed=None,
            consistency_mode="text_only",
            degraded_fields=(),
            input_digest="f" * 64,
            idempotency_key=f"w4f3-pure-{uuid4().hex}",
            keyframe_storage_path=None,
            keyframe_sha256=None,
            clip_storage_path=None,
            clip_sha256=None,
            clip_duration_seconds=None,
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
            voice_asset_id=None,
            locale="zh-CN",
            target_region=None,
            lip_sync_enabled=False,
        )
        with tenant_scope(tid):
            async with factory() as s, s.begin():
                sr = VideoShotRepository(s, tenant_id=tid)
                await sr.add_shot(pure_sh)
                await sr.create_shot_version(pure_ver)
                await sr.update_shot(
                    std_proj.id, pure_sid, values={"current_version_id": pure_vid, "current_version_number": 1}
                )
            pure_dir = tmp_path / "pure"
            pure_dir.mkdir(parents=True, exist_ok=True)
            res_tts = await executor._execute_shot_tts(
                project=std_proj,
                shot=pure_sh,
                version=pure_ver,
                limits=BudgetLimits(max_credits=10000),
                shot_dir=pure_dir,
                tenant_id=tid,
            )
            assert res_tts["storage_path"]
            assert len(tts_spy.calls) == 1
            assert tts_spy.calls[0].voice == "brief-voice-1"
    finally:
        await engine.dispose()


async def test_w4_acc_003_mcp_and_derive_locales_require_mandatory_talent_ids(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    monkeypatch.setattr(settings, "studio_feature_avatar_dubbing", True)
    monkeypatch.setattr(settings, "mcp_fake_store_registry_enabled", True)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    monkeypatch.setattr(settings, "paid_calls_enabled", True)
    try:
        # Workflow registry declares mandatory talent IDs
        av_wf = get_workflow_by_slug("avatar-product-direct")
        assert av_wf is not None
        assert "voice_asset_id" in av_wf["inputs"]["required"]
        dub_wf = get_workflow_by_slug("multilingual-dubbing")
        assert dub_wf is not None
        assert "voice_asset_id" in dub_wf["inputs"]["required"]

        tid, _bid, _sub, _sid, _csrf_tok = await _seed_and_login_tenant(
            app, factory, provider, label="w4f3-003"
        )
        await _grant_credits(factory, tid)
        av_id, vc_id = await _seed_talent_assets(factory)
        prod_id, _snap_id, _fact_id = await _seed_product_with_confirmed_fact(
            factory, tid, title="MCP Product", claim="温和保湿"
        )
        src_pid, _src_sid = await _seed_completed_project(
            factory, tid, tmp_path, title="MCP Dub Source", target_region="US", locale="zh-CN"
        )

        async with factory() as s, s.begin():
            owner_uid = await s.scalar(
                text(
                    "SELECT user_id FROM tenant_memberships WHERE tenant_id = :tid LIMIT 1"
                ),
                {"tid": tid},
            )
            key = await FakeStoreKeyRegistryService(s, settings).issue_key(
                tenant_id=tid,
                created_by=str(owner_uid),
                purpose="external_ai_tool",
                scopes=("store.mcp",),
                monthly_credit_budget=50000,
                single_run_cap=10000,
            )

        async with factory() as s:
            before_outbox = int(
                await s.scalar(select(func.count(VideoProjectOutboxEventRecord.id))) or 0
            )
            before_attempts = int(
                await s.scalar(select(func.count(VideoProjectSubmitAttemptRecord.id))) or 0
            )

        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            mcp_headers = {"Authorization": f"Bearer {key.raw_secret}"}
            cases = [
                (
                    "avatar_missing_voice",
                    "avatar-product-direct",
                    {
                        "product_id": str(prod_id),
                        "product_name": "MCP Product",
                        "selling_points": ["温和保湿"],
                        "avatar_asset_id": str(av_id),
                        "target_region": "CN",
                        "locale": "zh-CN",
                    },
                ),
                (
                    "dub_only_missing_voice",
                    "multilingual-dubbing",
                    {
                        "project_id": str(src_pid),
                        "target_locale": "en-US",
                        "target_region": "US",
                        "derivation_mode": "dub_only",
                    },
                ),
                (
                    "dub_lipsync_missing_avatar",
                    "multilingual-dubbing",
                    {
                        "project_id": str(src_pid),
                        "target_locale": "en-US",
                        "target_region": "US",
                        "derivation_mode": "dub_and_lipsync",
                        "voice_asset_id": str(vc_id),
                    },
                ),
            ]
            for label, wf_slug, wf_inputs in cases:
                r_q = await client.post(
                    "/mcp/v1",
                    headers=mcp_headers,
                    json=_rpc(
                        "tools/call",
                        {
                            "name": "sage_quote",
                            "arguments": {"workflow": wf_slug, "inputs": wf_inputs},
                        },
                    ),
                )
                assert r_q.status_code == 422, f"{label}: {r_q.status_code} {r_q.text}"
                err_data = r_q.json().get("error", {}).get("data", {})
                assert err_data.get("sage_code") == "TALENT_LICENSE_NOT_FOUND", (label, r_q.text)

        async with factory() as s:
            assert await _count_ledger(factory, tid) == 0
            assert (
                int(await s.scalar(select(func.count(VideoProjectOutboxEventRecord.id))) or 0)
                == before_outbox
            )
            assert (
                int(await s.scalar(select(func.count(VideoProjectSubmitAttemptRecord.id))) or 0)
                == before_attempts
            )
            audits = int(
                await s.scalar(
                    select(func.count(TalentLicenseAuditEventRecord.id)).where(
                        TalentLicenseAuditEventRecord.tenant_id == tid,
                        TalentLicenseAuditEventRecord.actor_channel == "mcp",
                        TalentLicenseAuditEventRecord.outcome == "blocked",
                    )
                )
                or 0
            )
            assert audits == 3

        # Service layer: derive_locales & estimate_derive_multilingual_project require voice_asset_id
        with tenant_scope(tid):
            with pytest.raises(TalentLicenseError) as exc_est:
                async with factory() as s:
                    await MultilingualDubbingService(
                        s, tenant_id=tid
                    ).estimate_derive_multilingual_project(
                        source_project_id=src_pid,
                        target_locale="en-US",
                        target_region="US",
                        derivation_mode="dub_only",
                        voice_asset_id=None,
                    )
            assert exc_est.value.code == "TALENT_LICENSE_NOT_FOUND"

            with pytest.raises(TalentLicenseError) as exc_der:
                async with factory() as s, s.begin():
                    await MultilingualDubbingService(
                        s, tenant_id=tid
                    ).derive_multilingual_project(
                        source_project_id=src_pid,
                        target_locales=["en-US"],
                        target_region="US",
                        derivation_mode="dub_only",
                        voice_asset_id=None,
                        actor_id="seller",
                    )
            assert exc_der.value.code == "TALENT_LICENSE_NOT_FOUND"
        assert await _count_ledger(factory, tid) == 0
    finally:
        await engine.dispose()


async def test_w4_acc_004_derive_aspect_ratios_entry_blocks_revoked_license_and_disabled_region(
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
            app, factory, provider, label="w4f3-004"
        )
        await _grant_credits(factory, tid)
        av_id, vc_id = await _seed_talent_assets(factory, regions=["CN", "US", "JP"])

        b9_pid, _ = await _seed_completed_project(
            factory,
            tid,
            tmp_path,
            title="B9 Revoke Source",
            target_region="CN",
            locale="zh-CN",
            shot_kind=ShotKind.AVATAR_TALKING_HEAD,
            avatar_asset_id=av_id,
            voice_asset_id=vc_id,
            lip_sync_enabled=True,
        )
        jp_pid, _ = await _seed_completed_project(
            factory,
            tid,
            tmp_path,
            title="JP Region Source",
            target_region="JP",
            locale="zh-CN",
            shot_kind=ShotKind.STANDARD_GEN,
        )

        # Revoke avatar license
        async with factory() as s, s.begin():
            await review_or_revoke_talent_asset(
                s,
                asset_id=av_id,
                owner_scope="platform",
                rights_status="revoked",
                actor_id="ops",
            )

        async with factory() as s:
            before_outbox_004 = int(
                await s.scalar(select(func.count(VideoProjectOutboxEventRecord.id))) or 0
            )
            before_attempts_004 = int(
                await s.scalar(select(func.count(VideoProjectSubmitAttemptRecord.id))) or 0
            )

        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)

            # 1. Revoked avatar on regenerate (dry_run=True and False) -> 422, 0 children, 0 ledger
            for dry in (True, False):
                r_rev = await client.post(
                    f"/api/v1/studio/video-projects/{b9_pid}/derive-aspect-ratios",
                    headers=_csrf(csrf, idem=f"rev-{dry}-{uuid4().hex}"),
                    json={
                        "target_aspect_ratios": ["16:9"],
                        "mode": "regenerate",
                        "dry_run": dry,
                    },
                )
                assert r_rev.status_code == 422, f"dry={dry}: {r_rev.status_code} {r_rev.text}"
                assert r_rev.json()["code"] == "TALENT_LICENSE_NOT_AUTHORIZED"

            # Re-authorize avatar, revoke voice -> regenerate still blocked
            async with factory() as s, s.begin():
                await review_or_revoke_talent_asset(
                    s,
                    asset_id=av_id,
                    owner_scope="platform",
                    rights_status="authorized",
                    actor_id="ops",
                )
                await review_or_revoke_talent_asset(
                    s,
                    asset_id=vc_id,
                    owner_scope="platform",
                    rights_status="revoked",
                    actor_id="ops",
                )

            r_vc_rev = await client.post(
                f"/api/v1/studio/video-projects/{b9_pid}/derive-aspect-ratios",
                headers=_csrf(csrf, idem=f"vcrev-{uuid4().hex}"),
                json={
                    "target_aspect_ratios": ["16:9"],
                    "mode": "regenerate",
                    "dry_run": False,
                },
            )
            assert r_vc_rev.status_code == 422, r_vc_rev.text
            assert r_vc_rev.json()["code"] == "TALENT_LICENSE_NOT_AUTHORIZED"

            # 2. Disabled region JP on BOTH crop_reframe and regenerate (dry_run=True and False) -> 422
            for mode in ("crop_reframe", "regenerate"):
                for dry in (True, False):
                    r_jp = await client.post(
                        f"/api/v1/studio/video-projects/{jp_pid}/derive-aspect-ratios",
                        headers=_csrf(csrf, idem=f"jp-{mode}-{dry}-{uuid4().hex}"),
                        json={
                            "target_aspect_ratios": ["16:9"],
                            "mode": mode,
                            "dry_run": dry,
                        },
                    )
                    assert r_jp.status_code == 422, f"{mode} dry={dry}: {r_jp.status_code} {r_jp.text}"
                    assert r_jp.json()["code"] == "TARGET_REGION_NOT_ENABLED"

            # Zero child projects created, zero ledger entries, zero outbox events
            r_children_b9 = await client.get(
                f"/api/v1/studio/video-projects?parent_project_id={b9_pid}"
            )
            assert r_children_b9.status_code == 200 and r_children_b9.json()["items"] == []
            r_children_jp = await client.get(
                f"/api/v1/studio/video-projects?parent_project_id={jp_pid}"
            )
            assert r_children_jp.status_code == 200 and r_children_jp.json()["items"] == []

        assert await _count_ledger(factory, tid) == 0
        async with factory() as s:
            assert (
                int(await s.scalar(select(func.count(VideoProjectOutboxEventRecord.id))) or 0)
                == before_outbox_004
            )
            assert (
                int(await s.scalar(select(func.count(VideoProjectSubmitAttemptRecord.id))) or 0)
                == before_attempts_004
            )
    finally:
        await engine.dispose()


async def test_w4_acc_002_paused_batch_reverts_zh_avatar_shot_before_tts_with_zero_ledger(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from app.adapters.db.batch_quota_models import VideoBatchRecord

    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    monkeypatch.setattr(settings, "studio_feature_avatar_dubbing", True)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    monkeypatch.setattr(settings, "paid_calls_enabled", True)
    try:
        tid, _bid, _sub, _sid, _csrf_tok = await _seed_and_login_tenant(
            app, factory, provider, label="w4f3-paused-b9"
        )
        await _grant_credits(factory, tid)
        av_id, vc_id = await _seed_talent_assets(factory)
        prod_id, snap_id, _fact_id = await _seed_product_with_confirmed_fact(
            factory, tid, title="Paused Batch Avatar Product", claim="温和舒适"
        )
        now = datetime.now(UTC)
        batch_id = uuid4()

        with tenant_scope(tid):
            async with factory() as s, s.begin():
                s.add(
                    VideoBatchRecord(
                        id=batch_id,
                        tenant_id=tid,
                        product_id=prod_id,
                        fact_snapshot_id=snap_id,
                        title="Paused Avatar Batch",
                        status="running",
                        target_duration_seconds=15,
                        variant_count=1,
                        sell_price_card_version="sell-provisional-v3",
                        created_at=now,
                        updated_at=now,
                    )
                )
                proj = VideoProject.create(
                    scene=SceneKey.FAST_MODE,
                    title="Paused Avatar Child",
                    brief={
                        "prompt": "avatar batch pause",
                        "aspect_ratio": "9:16",
                        "duration_seconds": 15,
                        "language": "zh-CN",
                        "target_region": "CN",
                    },
                    now=now,
                    fact_binding_mode=FactBindingMode.EXEMPT,
                    target_duration_seconds=15,
                    sell_price_card_version="sell-provisional-v3",
                    batch_id=batch_id,
                )
                await VideoProjectRepository(s, tenant_id=tid).add(proj)
                shot_id = uuid4()
                ver_id = uuid4()
                shot = VideoShot(
                    id=shot_id,
                    project_id=proj.id,
                    position=1,
                    visual_prompt="Avatar host speaks",
                    voiceover_text="温和舒适",
                    caption_text="温和舒适",
                    duration_seconds=5,
                    transition_type=TransitionType.NONE,
                    transition_duration_seconds=0.0,
                    bound_fact_ids=(),
                    status=ShotStatus.PENDING,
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
                    lip_sync_enabled=False,
                )
                ver = VideoShotVersion(
                    id=ver_id,
                    shot_id=shot_id,
                    project_id=proj.id,
                    version_number=1,
                    status=ShotStatus.PENDING,
                    prompt_snapshot=shot.visual_prompt,
                    voiceover_snapshot=shot.voiceover_text,
                    caption_snapshot=shot.caption_text,
                    duration_seconds=5,
                    requested_provider_duration_seconds=5,
                    bound_fact_ids_snapshot=(),
                    model="fake-avatar-v1",
                    resolution="720p",
                    aspect_ratio="9:16",
                    seed=None,
                    consistency_mode="text_only",
                    degraded_fields=(),
                    input_digest="f" * 64,
                    idempotency_key=f"w4f3-paused-{uuid4().hex}",
                    keyframe_storage_path=None,
                    keyframe_sha256=None,
                    clip_storage_path=None,
                    clip_sha256=None,
                    clip_duration_seconds=None,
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
                    lip_sync_enabled=False,
                )
                shot_repo = VideoShotRepository(s, tenant_id=tid)
                await shot_repo.add_shot(shot)
                await shot_repo.create_shot_version(ver)
                await shot_repo.update_shot(
                    proj.id,
                    shot_id,
                    values={"current_version_id": ver_id, "current_version_number": 1},
                )

        # Simulate another shot pausing the batch right as Stage 1 avatar finishes.
        stage1_state: dict[str, int] = {}

        class _PausingAvatarProvider(FakeAvatarProvider):
            async def get_status(self, submission: Any) -> Any:
                res = await super().get_status(submission)
                async with factory() as s, s.begin():
                    await s.execute(
                        text(
                            "UPDATE video_batches SET status = 'paused_insufficient_credits', "
                            "pause_reason = 'INSUFFICIENT_CREDITS' WHERE id = :bid"
                        ),
                        {"bid": batch_id},
                    )
                stage1_state["ledger_after_stage1"] = await _count_ledger(factory, tid, proj.id)
                return res

        tts_spy = _CountingTtsProvider()
        dub_spy = _CountingTtsProvider()
        av_spy = _PausingAvatarProvider()
        vid_spy = _CountingVideoProvider()
        executor = VideoShotExecutor(
            session_factory=factory,
            video_provider=vid_spy,  # type: ignore[arg-type]
            tts_provider=tts_spy,  # type: ignore[arg-type]
            dubbing_tts_provider=dub_spy,  # type: ignore[arg-type]
            avatar_provider=av_spy,
            default_voice_id="5mZxJZhSmJTjL7GoYfYI",
            intake=_DummyIntake(),  # type: ignore[arg-type]
            probe=_DummyProbe(),  # type: ignore[arg-type]
            assembler=_DummyAssembler(),  # type: ignore[arg-type]
            journal=DbVideoProjectStepJournal(factory, tenant_id=tid),
            output_root=tmp_path,
            budget_limits=BudgetLimits(max_video_seconds=120, max_paid_submits=30, max_credits=10000),
            requeue_on_poll_pending=False,
            tenant_id=tid,
        )

        with tenant_scope(tid):
            result = await executor.execute_shot_version(proj.id, ver_id, tenant_id=tid)
        assert "ledger_after_stage1" in stage1_state
        assert result.status is ShotStatus.PENDING
        assert result.clip_storage_path is not None
        assert result.tts_storage_path is None
        assert tts_spy.calls == []
        assert dub_spy.calls == []
        async with factory() as s:
            ledger_rows = list(
                await s.scalars(
                    select(PointsLedgerEntryRecord).where(
                        PointsLedgerEntryRecord.tenant_id == tid,
                        PointsLedgerEntryRecord.project_id == proj.id,
                    )
                )
            )
        assert stage1_state["ledger_after_stage1"] == 1
        # Only Stage 1 avatar reserve + settle entries exist; zero TTS/dubbing entries.
        assert len(ledger_rows) == 2
        assert {r.entry_type for r in ledger_rows} == {"reserve", "settle"}
        assert {r.operation for r in ledger_rows} == {"avatar_video"}
    finally:
        await engine.dispose()
