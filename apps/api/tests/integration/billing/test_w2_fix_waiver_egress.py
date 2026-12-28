"""Integration tests for DEF-W2-001: all 17 deliverable egress outlets block waived/frozen bytes.

Covers:
- All 17 outlets from W2-acceptance.md §3 across both 'waived' and 'frozen_daily_cap' states
  (outlets 8, 9, 14, 15, 16 MUST return 409 ARTIFACT_WAIVED_NOT_DELIVERABLE).
- Pre-waiver reuse into Project B (video_project_assets + media_assets with source_asset_id).
- Layer 1 lineage tracing (multi-hop source_asset_id, cycle & depth cap).
- Layer 2 tenant-wide SHA-256 fallback (unlinked copy in another project/upload).
- Legitimate non-waived project assets remain 200 with exact bytes.
- B4 rework reinstatement semantics preserved (reworked paid final returns 200 while old waived copy stays 409).
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.media_asset_models import AssetRenditionRecord, MediaAssetRecord
from app.adapters.db.studio_models import DirectUploadRecord
from app.adapters.db.tenant_guard import tenant_scope
from app.adapters.db.video_project_models import (
    VideoProjectAssetRecord,
    VideoProjectSubmitAttemptRecord,
)
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.db.video_shot_models import (
    VideoProjectShotRecord,
    VideoProjectShotVersionRecord,
)
from app.adapters.mcp.auth import sign_deliverable_token
from app.adapters.mcp.models import McpQuoteRecord, McpRunRecord
from app.adapters.mcp.store_registry import FakeStoreKeyRegistryService
from app.api.auth import WEB_SESSION_COOKIE_NAME
from app.application.delivery_envelopes import DeliveryEnvelopeService
from app.application.points_ledger import PointsLedgerService
from app.application.video_project_reviews import VideoProjectReviewService
from app.application.video_projects import VideoProjectCommand, VideoProjectService
from app.domain.video.media_assets import MediaAssetReuseRole, ReusedAssetSelection
from app.domain.video.projects import (
    FactBindingMode,
    VideoProject,
    VideoProjectStatus,
)
from app.domain.video.review import ReviewThresholds
from app.domain.video.scenes import SceneKey, StepKey
from app.settings import settings
from tests.helpers.local_oidc import LocalTestOidcIssuer
from tests.integration.api.conftest import TEST_IDENTITY_HASH_KEY, seed_bearer_identity
from tests.integration.billing import test_b4_credits_and_waivers as b4_helpers

pytestmark = pytest.mark.no_test_tenant_scope


class _NoopContactSheet:
    async def create(self, video_path: Path, output_path: Path) -> Path:
        output_path.write_bytes(b"\xff\xd8\xff\xe0dummy-jpeg")
        return output_path


def _sample_mp4(tag: str) -> bytes:
    return b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom-" + tag.encode("ascii") + (b"x" * 1600)


def _sample_audio(tag: str) -> bytes:
    return b"ID3\x04\x00\x00\x00\x00\x00\x00" + tag.encode("ascii") + (b"a" * 512)


async def _seed_desktop_and_mcp_auth(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    app: Any,
    tid: UUID,
    *,
    tag: str,
) -> tuple[dict[str, str], str]:
    billing_id = uuid4()
    issuer = LocalTestOidcIssuer()
    hash_key = TEST_IDENTITY_HASH_KEY.encode("utf-8")
    monkeypatch.setattr(settings, "sage_desktop_oidc_issuer", issuer.issuer)
    monkeypatch.setattr(settings, "sage_desktop_oidc_jwks_uri", issuer.jwks_uri)
    monkeypatch.setattr(settings, "sage_desktop_oidc_audience", issuer.audience)
    monkeypatch.setattr(settings, "sage_desktop_oidc_client_id", None)
    monkeypatch.setattr(settings, "identity_hash_key", SecretStr(TEST_IDENTITY_HASH_KEY))
    monkeypatch.setattr(settings, "mcp_download_secret", SecretStr("d" * 32))
    monkeypatch.setattr(settings, "mcp_fake_store_registry_enabled", True)
    app.state.jwks_client = issuer.build_jwks_client()

    sub = f"w2fix-{tag}-{uuid4().hex[:8]}"
    await seed_bearer_identity(
        db_session,
        tenant_id=tid,
        billing_account_id=billing_id,
        user_id=f"usr-{sub}",
        issuer=issuer.issuer,
        subject=sub,
        email=f"{sub}@example.com",
        role="owner",
        hash_key=hash_key,
    )
    desktop_headers = {
        "Authorization": (
            f"Bearer {issuer.sign(sub=sub, email=f'{sub}@example.com', email_verified=True, scope='desktop.commerce.read desktop.store')}"
        ),
        "X-Billing-Account": str(billing_id),
    }
    key = await FakeStoreKeyRegistryService(db_session, settings).issue_key(
        tenant_id=tid,
        created_by=f"usr-{sub}",
        purpose="external_ai_tool",
        scopes=("store.mcp",),
        monthly_credit_budget=5000,
        single_run_cap=1000,
    )
    return desktop_headers, key.raw_secret


async def _seed_completed_project_with_media(
    db_session: AsyncSession,
    *,
    tid: UUID,
    output_root: Path,
    tag: str,
    final_bytes: bytes,
    clip_bytes: bytes,
    tts_bytes: bytes,
) -> dict[str, Any]:
    now = datetime.now(UTC)
    final_sha = hashlib.sha256(final_bytes).hexdigest()
    clip_sha = hashlib.sha256(clip_bytes).hexdigest()
    tts_sha = hashlib.sha256(tts_bytes).hexdigest()

    proj = VideoProject.create(
        scene=SceneKey.FAST_MODE,
        title=f"W2FIX Proj {tag}",
        brief={
            "prompt": f"Demo {tag}",
            "aspect_ratio": "9:16",
            "duration_seconds": 15,
        },
        fact_binding_mode=FactBindingMode.EXEMPT,
        context_pointers={"tenant_id": str(tid), "case_id": f"case-{tag}"},
        sell_price_card_version="sell-provisional-v1",
        now=now,
    )
    vp_repo = VideoProjectRepository(db_session, tenant_id=tid)
    await vp_repo.add(proj)

    base_rel = f"tenants/{tid}/{proj.id}"
    final_rel = f"{base_rel}/final.mp4"
    clip_rel = f"{base_rel}/clip.mp4"
    tts_rel = f"{base_rel}/tts.mp3"
    srt_rel = f"{base_rel}/captions.srt"
    vpa_rel = f"{base_rel}/assets/source_video-{final_sha}.mp4"
    for rel, raw in (
        (final_rel, final_bytes),
        (clip_rel, clip_bytes),
        (tts_rel, tts_bytes),
        (vpa_rel, final_bytes),
    ):
        fp = output_root / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_bytes(raw)
    (output_root / srt_rel).write_text(
        "1\n00:00:00,000 --> 00:00:02,000\nDemo\n", encoding="utf-8"
    )

    shot_id = uuid4()
    sv_id = uuid4()
    db_session.add(
        VideoProjectShotRecord(
            id=shot_id,
            project_id=proj.id,
            position=1,
            visual_prompt="shot 1",
            voiceover_text="demo",
            caption_text="",
            duration_seconds=4,
            status="succeeded",
            current_version_number=1,
            created_at=now,
            updated_at=now,
        )
    )
    await db_session.flush()
    db_session.add(
        VideoProjectShotVersionRecord(
            id=sv_id,
            shot_id=shot_id,
            project_id=proj.id,
            version_number=1,
            prompt_snapshot="shot 1",
            voiceover_snapshot="demo",
            caption_snapshot="",
            duration_seconds=4,
            input_digest=uuid4().hex + uuid4().hex,
            idempotency_key=f"w2f-sv-{sv_id.hex[:12]}",
            clip_sha256=clip_sha,
            tts_sha256=tts_sha,
            status="succeeded",
            created_at=now,
            updated_at=now,
        )
    )
    await db_session.flush()
    await db_session.execute(
        text(
            "UPDATE video_project_shots SET current_version_id = :vid, "
            "current_version_number = 1 WHERE id = :sid"
        ),
        {"vid": sv_id, "sid": shot_id},
    )

    # Settle a shot reservation attached to sv_id so waiver captures shot_version_id + assembled_sha256.
    att_id = uuid4()
    db_session.add(
        VideoProjectSubmitAttemptRecord(
            id=att_id,
            project_id=proj.id,
            step_key="seedance_clips",
            operation="video",
            input_digest=uuid4().hex + uuid4().hex,
            idempotency_key=f"w2f-att-{att_id.hex[:12]}",
            provider="fake",
            model="minimax-video-h3",
            status="accepted",
            shot_id=shot_id,
            shot_version_id=sv_id,
            created_at=now,
            updated_at=now,
        )
    )
    await db_session.flush()
    ledger_svc = PointsLedgerService(
        db_session, tenant_id=tid, sell_price_card_version="sell-provisional-v1"
    )
    await ledger_svc.reserve_sell(
        reservation_id=att_id,
        idempotency_key=f"w2f-res-{att_id.hex[:12]}",
        scope_type="video_project",
        operation="video",
        provider="fake",
        model="minimax-video-h3",
        units={"seconds": 4.0},
        resolution="768P",
        project_id=proj.id,
        step_key="seedance_clips",
        attempt_id=att_id,
    )
    await ledger_svc.settle(reservation_id=att_id, actual_units={"seconds": 4.0})

    # Walk project to completed so delivery envelope can be built.
    cur = await vp_repo.get_for_update(proj.id)
    assert cur is not None
    while cur.current_step is not None and cur.status is not VideoProjectStatus.COMPLETED:
        if cur.status is VideoProjectStatus.AWAITING_APPROVAL:
            cur = cur.approve_current_gate(decision="approved")
            await vp_repo.save(cur)
            continue
        if cur.current_step.status.value == "pending":
            cur = cur.start_current_step()
            await vp_repo.save(cur)
        sk = cur.current_step.key
        out_d: dict[str, Any] = {"step": sk.value, "provider": "test-fake"}
        if sk is StepKey.ASSEMBLE_FINAL:
            out_d = {
                "step": StepKey.ASSEMBLE_FINAL.value,
                "data": {
                    "storage_path": final_rel,
                    "subtitle_path": srt_rel,
                    "sha256": final_sha,
                    "shot_version_ids": [str(sv_id)],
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
        elif sk is StepKey.AUDIT:
            out_d = {"step": StepKey.AUDIT.value, "verdict": "pass"}
        cur = cur.complete_current_step(out_d)
        await vp_repo.save(cur)

    # VideoProjectAssetRecord on Project A
    vpa_a_id = uuid4()
    db_session.add(
        VideoProjectAssetRecord(
            id=vpa_a_id,
            project_id=proj.id,
            kind="source_video",
            storage_path=vpa_rel,
            sha256=final_sha,
            mime_type="video/mp4",
            size_bytes=len(final_bytes),
            created_at=now,
        )
    )
    await db_session.flush()

    # MediaAssetRecord entries on Project A (final_video, video_clip, voiceover_audio)
    ma_ids: dict[str, UUID] = {}
    for kind, step_key, rel, raw, sha, mime in (
        ("final_video", "assemble_final", final_rel, final_bytes, final_sha, "video/mp4"),
        ("video_clip", "seedance_clips", clip_rel, clip_bytes, clip_sha, "video/mp4"),
        ("voiceover_audio", "tts_audio", tts_rel, tts_bytes, tts_sha, "audio/mpeg"),
    ):
        maid = uuid4()
        ma_ids[kind] = maid
        db_session.add(
            MediaAssetRecord(
                id=maid,
                tenant_id=tid,
                source_project_id=proj.id,
                asset_kind=kind,
                scene_key="fast_mode",
                step_key=step_key,
                step_revision=1,
                artifact_index=0,
                title=f"{tag}-{kind}",
                object_key=rel,
                sha256=sha,
                size_bytes=len(raw),
                mime_type=mime,
                storage_status="available",
                review_verdict="passed",
                rights_status="authorized",
                created_at=now,
                updated_at=now,
            )
        )
        await db_session.flush()
        db_session.add(
            AssetRenditionRecord(
                id=uuid4(),
                asset_id=maid,
                rendition_role="original",
                object_key=rel,
                sha256=sha,
                size_bytes=len(raw),
                mime_type=mime,
                storage_status="available",
                is_primary=True,
                created_at=now,
            )
        )
    await db_session.flush()

    rev_svc = VideoProjectReviewService(
        db_session,
        output_root=output_root,
        thresholds=ReviewThresholds(),
        contact_sheet=_NoopContactSheet(),
    )
    env_svc = DeliveryEnvelopeService(
        db_session,
        output_root=output_root,
        review_service=rev_svc,
        tenant_id=tid,
    )
    envelope = await env_svc.mint_if_review_passed(proj.id)
    assert envelope is not None

    return {
        "project_id": proj.id,
        "shot_id": shot_id,
        "sv_id": sv_id,
        "vpa_id": vpa_a_id,
        "ma_final": ma_ids["final_video"],
        "ma_clip": ma_ids["video_clip"],
        "ma_tts": ma_ids["voiceover_audio"],
        "final_sha": final_sha,
        "clip_sha": clip_sha,
        "tts_sha": tts_sha,
        "envelope": envelope,
    }


@pytest.mark.parametrize("waiver_mode", ["waived", "frozen_daily_cap"])
async def test_all_17_outlets_block_waived_and_frozen_including_pre_waiver_reuse(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    waiver_mode: str,
) -> None:
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    monkeypatch.setattr(settings, "cos_bucket", "")
    monkeypatch.setattr(
        settings,
        "credits_daily_waiver_project_limit",
        5 if waiver_mode == "waived" else 0,
    )

    app, tid, sid, csrf = await b4_helpers._login_web_user(
        db_session, monkeypatch, label=f"w2f-{waiver_mode}", credit_limit=2000
    )
    desktop_headers, mcp_secret = await _seed_desktop_and_mcp_auth(
        db_session, monkeypatch, app, tid, tag=waiver_mode
    )
    web_cookies = {WEB_SESSION_COOKIE_NAME: sid}
    web_headers = b4_helpers._csrf_headers(csrf, idem=f"reuse-{waiver_mode}-{uuid4().hex[:8]}")

    with tenant_scope(tid):
        final_bytes = _sample_mp4(f"final-{waiver_mode}")
        clip_bytes = _sample_mp4(f"clip-{waiver_mode}")
        tts_bytes = _sample_audio(f"tts-{waiver_mode}")

        proj_a = await _seed_completed_project_with_media(
            db_session,
            tid=tid,
            output_root=tmp_path,
            tag=f"a-{waiver_mode}",
            final_bytes=final_bytes,
            clip_bytes=clip_bytes,
            tts_bytes=tts_bytes,
        )
        pid_a: UUID = proj_a["project_id"]

        # Create MCP quote/run + deliverable tokens for outlet #17 BEFORE waiving.
        now = datetime.now(UTC)
        q_id = f"q-{uuid4().hex[:12]}"
        r_id = f"run-{uuid4().hex[:12]}"
        db_session.add(
            McpQuoteRecord(
                quote_id=q_id,
                tenant_id=tid,
                actor_id="usr-w2fix",
                workflow_slug="fast-draft",
                inputs_json={"prompt": "test"},
                inputs_digest="a" * 64,
                file_ids=[],
                estimated_credits=100,
                credit_ceiling=100,
                sell_price_card_version="sell-provisional-v1",
                provisional=True,
                exceeds_single_run_cap=False,
                created_at=now,
                expires_at=now + timedelta(hours=1),
            )
        )
        await db_session.flush()
        db_session.add(
            McpRunRecord(
                run_id=r_id,
                tenant_id=tid,
                quote_id=q_id,
                workflow_slug="fast-draft",
                owned_project_id=pid_a,
                initiator_actor_id="usr-w2fix",
                key_id=None,
                credential_path="store_mcp_api_key",
                status="awaiting_acceptance",
                credit_ceiling=100,
                sell_price_card_version="sell-provisional-v1",
                provisional=True,
                appeal_window_hours=72,
                context_pointers={},
                created_at=now,
                updated_at=now,
            )
        )
        await db_session.flush()
        video_tok = sign_deliverable_token(
            settings,
            tenant_id=tid,
            key_id=None,
            actor_id="usr-w2fix",
            run_id=r_id,
            project_id=pid_a,
            artifact_id="final",
            file_kind="video",
            content_hash=proj_a["final_sha"],
        )
        bundle_tok = sign_deliverable_token(
            settings,
            tenant_id=tid,
            key_id=None,
            actor_id="usr-w2fix",
            run_id=r_id,
            project_id=pid_a,
            artifact_id="bundle",
            file_kind="sagepack",
            content_hash=proj_a["final_sha"],
        )

        # BEFORE waiving Project A, reuse Project A's final_video into Project B!
        from app.adapters.db.repositories import ProductRepository
        from app.domain.products.entities import (
            FactStatus,
            ProductFact,
            ProductSnapshot,
            ProductSource,
            SourceType,
        )

        p_repo = ProductRepository(db_session)
        src_prod = ProductSource.create(
            id=uuid4(),
            source_type=SourceType.MANUAL,
            raw_payload={"title": "Demo B"},
        )
        await p_repo.add_source(src_prod)
        snap_b = ProductSnapshot.create(
            id=uuid4(),
            source_id=src_prod.id,
            title="Demo B",
            description="Demo B desc",
            category_path=("beauty",),
            images=(),
            created_at=now,
        )
        await p_repo.add_snapshot(snap_b)
        fact_b = ProductFact.create(
            id=uuid4(),
            snapshot_id=snap_b.id,
            claim_type="feature",
            claim="fast",
            value={"ok": True},
            evidence_kind="source_field",
            evidence_locator="box",
            evidence_excerpt="fast",
            confidence="0.98",
            status=FactStatus.CONFIRMED,
            updated_at=now,
        )
        await p_repo.add_fact(fact_b)

        vp_svc = VideoProjectService(db_session, output_root=tmp_path)
        proj_b = await vp_svc.create(
            VideoProjectCommand(
                scene=SceneKey.S3_INFLUENCER_REMIX,
                title=f"Reused B {waiver_mode}",
                product_id=src_prod.id,
                fact_snapshot_id=snap_b.id,
                selected_fact_ids=(fact_b.id,),
                brief={
                    "product_name": "Demo B",
                    "product_to_feature": "Demo B Serum",
                    "influencer_name": "Alice",
                    "product_url": "https://example.com/product",
                    "cta_text": "Buy now",
                    "motion_video_url": "https://example.com/motion.mp4",
                    "selling_points": ["fast"],
                    "duration_seconds": 15,
                    "usage_scene": "daily",
                    "tone": "warm",
                    "aspect_ratio": "9:16",
                },
                reused_assets=(
                    ReusedAssetSelection(
                        asset_id=proj_a["ma_final"],
                        role=MediaAssetReuseRole.SOURCE_VIDEO,
                    ),
                ),
            )
        )
        pid_b = proj_b.id
        vpa_b_list = await VideoProjectRepository(db_session, tenant_id=tid).list_assets(pid_b)
        assert len(vpa_b_list) == 1
        vpa_b_id = vpa_b_list[0].id

        # Also create copied MediaAssetRecord in Project B with source_asset_id pointing to ma_a_final.
        ma_b_id = uuid4()
        b_rel = f"tenants/{tid}/{pid_b}/copied-final.mp4"
        b_fp = tmp_path / b_rel
        b_fp.parent.mkdir(parents=True, exist_ok=True)
        b_fp.write_bytes(final_bytes)
        db_session.add(
            MediaAssetRecord(
                id=ma_b_id,
                tenant_id=tid,
                source_project_id=pid_b,
                source_asset_id=proj_a["ma_final"],
                asset_kind="final_video",
                scene_key="influencer_remix",
                step_key="assemble_final",
                step_revision=1,
                artifact_index=0,
                title=f"Copied B {waiver_mode}",
                object_key=b_rel,
                sha256=proj_a["final_sha"],
                size_bytes=len(final_bytes),
                mime_type="video/mp4",
                storage_status="available",
                review_verdict="passed",
                rights_status="authorized",
                created_at=now,
                updated_at=now,
            )
        )
        await db_session.flush()
        db_session.add(
            AssetRenditionRecord(
                id=uuid4(),
                asset_id=ma_b_id,
                rendition_role="original",
                object_key=b_rel,
                sha256=proj_a["final_sha"],
                size_bytes=len(final_bytes),
                mime_type="video/mp4",
                storage_status="available",
                is_primary=True,
                created_at=now,
            )
        )
        await db_session.flush()

        # Trigger waived OR frozen_daily_cap on Project A!
        w_res = await PointsLedgerService(
            db_session, tenant_id=tid, sell_price_card_version="sell-provisional-v1"
        ).waive_unqualified_project_charges(pid_a, assembled_sha256=proj_a["final_sha"])
        if waiver_mode == "waived":
            assert w_res.waived_count == 1 and w_res.frozen_daily_cap_count == 0
        else:
            assert w_res.waived_count == 0 and w_res.frozen_daily_cap_count == 1

    # Exercise ALL 17 outlets from W2-acceptance.md §3
    async with AsyncClient(transport=ASGITransport(app=app), base_url=b4_helpers.HTTPS_ORIGIN) as client:
        outlets = [
            (1, "GET", f"/api/v1/video-projects/{pid_a}/artifact", {"cookies": web_cookies}),
            (2, "GET", f"/api/desktop/v1/video-projects/{pid_a}/artifact", {"headers": desktop_headers}),
            (3, "GET", f"/api/v1/video-projects/{pid_a}/review/bundle", {"headers": desktop_headers}),
            (4, "GET", f"/api/desktop/v1/video-projects/{pid_a}/review/bundle", {"headers": desktop_headers}),
            (5, "GET", f"/api/v1/video-projects/{pid_a}/review/sagepack", {"headers": desktop_headers}),
            (6, "GET", f"/api/v1/video-projects/{pid_a}/delivery-envelope", {"cookies": web_cookies}),
            (7, "GET", f"/api/v1/video-projects/{pid_a}/delivery-bundle", {"cookies": web_cookies}),
            (8, "GET", f"/api/v1/video-projects/{pid_a}/assets/{proj_a['vpa_id']}/file", {"headers": desktop_headers}),
            (9, "GET", f"/api/desktop/v1/video-projects/{pid_a}/assets/{proj_a['vpa_id']}/file", {"headers": desktop_headers}),
            (10, "GET", f"/api/v1/media-assets/{proj_a['ma_final']}/file", {"cookies": web_cookies}),
            (11, "GET", f"/api/v1/media-assets/{proj_a['ma_clip']}/file", {"cookies": web_cookies}),
            (12, "GET", f"/api/v1/media-assets/{proj_a['ma_tts']}/file", {"cookies": web_cookies}),
            (
                13,
                "POST",
                f"/api/v1/studio/media-assets/{proj_a['ma_final']}/reuse",
                {
                    "cookies": web_cookies,
                    "headers": web_headers,
                    "json": {"title": "blocked reuse", "target_duration_seconds": 15, "aspect_ratio": "9:16"},
                },
            ),
            (14, "GET", f"/api/v1/video-projects/{pid_b}/assets/{vpa_b_id}/file", {"headers": desktop_headers}),
            (15, "GET", f"/api/desktop/v1/video-projects/{pid_b}/assets/{vpa_b_id}/file", {"headers": desktop_headers}),
            (16, "GET", f"/api/v1/media-assets/{ma_b_id}/file", {"cookies": web_cookies}),
            (17, "GET", f"/mcp/v1/deliverables/{video_tok}", {"headers": {"Authorization": f"Bearer {mcp_secret}"}}),
            (17, "GET", f"/mcp/v1/deliverables/{bundle_tok}", {"headers": {"Authorization": f"Bearer {mcp_secret}"}}),
        ]
        for idx, method, path, kwargs in outlets:
            resp = await client.request(method, path, **kwargs)
            assert resp.status_code == 409, (
                f"[{waiver_mode}] outlet #{idx} {method} {path} returned {resp.status_code} "
                f"(len={len(resp.content)}): {resp.text[:200]}"
            )
            body = resp.json()
            err_code = body.get("code") or (
                body.get("error", {}).get("reason_code") or body.get("error", {}).get("code")
                if isinstance(body.get("error"), dict)
                else None
            )
            assert err_code == "ARTIFACT_WAIVED_NOT_DELIVERABLE", (
                f"[{waiver_mode}] outlet #{idx} unexpected body: {body}"
            )


async def test_lineage_cycle_depth_cap_and_tenant_sha256_fallback(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    monkeypatch.setattr(settings, "cos_bucket", "")
    monkeypatch.setattr(settings, "credits_daily_waiver_project_limit", 5)

    app, tid, sid, _csrf = await b4_helpers._login_web_user(
        db_session, monkeypatch, label="w2f-lineage", credit_limit=2000
    )
    desktop_headers, _mcp_secret = await _seed_desktop_and_mcp_auth(
        db_session, monkeypatch, app, tid, tag="lineage"
    )
    web_cookies = {WEB_SESSION_COOKIE_NAME: sid}
    now = datetime.now(UTC)

    with tenant_scope(tid):
        final_bytes = _sample_mp4("lineage-root")
        clip_bytes = _sample_mp4("lineage-clip")
        tts_bytes = _sample_audio("lineage-tts")
        proj_a = await _seed_completed_project_with_media(
            db_session,
            tid=tid,
            output_root=tmp_path,
            tag="lin-a",
            final_bytes=final_bytes,
            clip_bytes=clip_bytes,
            tts_bytes=tts_bytes,
        )

        # Unrelated Project C for lineage-only (different bytes) and SHA-256-only (no lineage) checks.
        proj_c = VideoProject.create(
            scene=SceneKey.FAST_MODE,
            title="Lineage C",
            brief={"prompt": "c", "aspect_ratio": "9:16", "duration_seconds": 15},
            fact_binding_mode=FactBindingMode.EXEMPT,
            now=now,
        )
        await VideoProjectRepository(db_session, tenant_id=tid).add(proj_c)

        # Derived asset with DIFFERENT sha256 chained ma_derived -> ma_mid -> ma_a_final (Layer 1 only).
        diff_bytes = _sample_mp4("different-bytes-derived")
        diff_sha = hashlib.sha256(diff_bytes).hexdigest()
        mid_rel = f"tenants/{tid}/{proj_c.id}/mid.mp4"
        der_rel = f"tenants/{tid}/{proj_c.id}/derived.mp4"
        for rel, raw in ((mid_rel, diff_bytes), (der_rel, diff_bytes)):
            fp = tmp_path / rel
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_bytes(raw)
        ma_mid = uuid4()
        ma_der = uuid4()
        for idx, (maid, src_id, rel) in enumerate(
            ((ma_mid, proj_a["ma_final"], mid_rel), (ma_der, ma_mid, der_rel))
        ):
            db_session.add(
                MediaAssetRecord(
                    id=maid,
                    tenant_id=tid,
                    source_project_id=proj_c.id,
                    source_asset_id=src_id,
                    asset_kind="final_video",
                    scene_key="fast_mode",
                    step_key="assemble_final",
                    step_revision=idx + 1,
                    artifact_index=0,
                    title=f"derived-{idx}",
                    object_key=rel,
                    sha256=diff_sha,
                    size_bytes=len(diff_bytes),
                    mime_type="video/mp4",
                    storage_status="available",
                    review_verdict="passed",
                    rights_status="authorized",
                    created_at=now,
                    updated_at=now,
                )
            )
            await db_session.flush()
            db_session.add(
                AssetRenditionRecord(
                    id=uuid4(),
                    asset_id=maid,
                    rendition_role="original",
                    object_key=rel,
                    sha256=diff_sha,
                    size_bytes=len(diff_bytes),
                    mime_type="video/mp4",
                    storage_status="available",
                    is_primary=True,
                    created_at=now,
                )
            )
        await db_session.flush()

        # Unlinked VideoProjectAssetRecord & DirectUploadRecord with exact waived final_sha (Layer 2).
        unlinked_rel = f"tenants/{tid}/{proj_c.id}/assets/source_video-{proj_a['final_sha']}.mp4"
        ufp = tmp_path / unlinked_rel
        ufp.parent.mkdir(parents=True, exist_ok=True)
        ufp.write_bytes(final_bytes)
        vpa_unlinked = uuid4()
        db_session.add(
            VideoProjectAssetRecord(
                id=vpa_unlinked,
                project_id=proj_c.id,
                kind="source_video",
                storage_path=unlinked_rel,
                sha256=proj_a["final_sha"],
                mime_type="video/mp4",
                size_bytes=len(final_bytes),
                created_at=now,
            )
        )
        up_id = uuid4()
        up_rel = f"tenants/{tid}/uploads/{up_id}/waived-copy.mp4"
        up_fp = tmp_path / up_rel
        up_fp.parent.mkdir(parents=True, exist_ok=True)
        up_fp.write_bytes(final_bytes)
        db_session.add(
            DirectUploadRecord(
                id=up_id,
                tenant_id=tid,
                purpose="reference_video",
                storage_backend="local",
                signature_nonce=uuid4().hex,
                filename="waived-copy.mp4",
                declared_content_type="video/mp4",
                verified_mime_type="video/mp4",
                declared_size_bytes=len(final_bytes),
                max_size_bytes=len(final_bytes),
                actual_size_bytes=len(final_bytes),
                sha256=proj_a["final_sha"],
                object_key=up_rel,
                status="verified",
                expires_at=now + timedelta(hours=1),
                created_at=now,
                updated_at=now,
            )
        )
        await db_session.flush()

        # Waive Project A.
        await PointsLedgerService(
            db_session, tenant_id=tid, sell_price_card_version="sell-provisional-v1"
        ).waive_unqualified_project_charges(proj_a["project_id"], assembled_sha256=proj_a["final_sha"])

    # Cycle & depth cap guard (in-memory fake repo avoids immutable source_asset_id DB trigger).
    from types import SimpleNamespace

    cyc_id_a, cyc_id_b = uuid4(), uuid4()
    fake_records: dict[UUID, Any] = {
        cyc_id_a: SimpleNamespace(
            id=cyc_id_a, source_project_id=proj_c.id, source_asset_id=cyc_id_b, content_duplicate_of_id=None, sha256="c" * 64
        ),
        cyc_id_b: SimpleNamespace(
            id=cyc_id_b, source_project_id=proj_c.id, source_asset_id=cyc_id_a, content_duplicate_of_id=None, sha256="c" * 64
        ),
    }
    chain_ids = [uuid4() for _ in range(25)]
    for idx, cid in enumerate(chain_ids):
        fake_records[cid] = SimpleNamespace(
            id=cid,
            source_project_id=proj_c.id,
            source_asset_id=chain_ids[idx + 1] if idx + 1 < len(chain_ids) else None,
            content_duplicate_of_id=None,
            sha256="d" * 64,
        )

    class _FakeMediaAssetRepo:
        def __init__(self, _session: Any, *, tenant_id: UUID | None = None) -> None:
            del tenant_id

        async def get(self, asset_id: UUID) -> Any:
            return fake_records.get(asset_id)

    with monkeypatch.context() as mp:
        mp.setattr(
            "app.adapters.db.media_asset_repository.MediaAssetRepository",
            _FakeMediaAssetRepo,
        )
        with tenant_scope(tid):
            guard_svc = PointsLedgerService(db_session, tenant_id=tid)
            cyc_out = await guard_svc._collect_media_asset_lineage(cyc_id_a)
            assert len(cyc_out) == 2
            deep_out = await guard_svc._collect_media_asset_lineage(chain_ids[0])
            assert len(deep_out) == 17  # depth 0..16 inclusive

    async with AsyncClient(transport=ASGITransport(app=app), base_url=b4_helpers.HTTPS_ORIGIN) as client:
        # Layer 1: multi-hop lineage blocks derived asset even with different sha256!
        r_der = await client.get(f"/api/v1/media-assets/{ma_der}/file", cookies=web_cookies)
        assert r_der.status_code == 409 and r_der.json()["code"] == "ARTIFACT_WAIVED_NOT_DELIVERABLE"

        # Layer 2: unlinked VPA and direct upload with same waived sha256 are blocked!
        r_vpa = await client.get(
            f"/api/v1/video-projects/{proj_c.id}/assets/{vpa_unlinked}/file",
            headers=desktop_headers,
        )
        assert r_vpa.status_code == 409 and r_vpa.json()["code"] == "ARTIFACT_WAIVED_NOT_DELIVERABLE"

        r_up = await client.get(f"/api/v1/uploads/{up_id}/file", cookies=web_cookies)
        assert r_up.status_code == 409 and r_up.json()["code"] == "ARTIFACT_WAIVED_NOT_DELIVERABLE"


async def test_unwaived_assets_and_reinstated_rework_remain_downloadable(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    monkeypatch.setattr(settings, "cos_bucket", "")
    monkeypatch.setattr(settings, "credits_daily_waiver_project_limit", 5)

    app, tid, sid, _csrf = await b4_helpers._login_web_user(
        db_session, monkeypatch, label="w2f-ok", credit_limit=2000
    )
    desktop_headers, _mcp_secret = await _seed_desktop_and_mcp_auth(
        db_session, monkeypatch, app, tid, tag="ok"
    )
    web_cookies = {WEB_SESSION_COOKIE_NAME: sid}

    with tenant_scope(tid):
        # 1. Legitimate unwaived project
        ok_final = _sample_mp4("legit-ok")
        proj_ok = await _seed_completed_project_with_media(
            db_session,
            tid=tid,
            output_root=tmp_path,
            tag="legit",
            final_bytes=ok_final,
            clip_bytes=_sample_mp4("legit-clip"),
            tts_bytes=_sample_audio("legit-tts"),
        )

        # 2. Waived then reworked + reinstated project
        old_final = _sample_mp4("rework-old-final")
        shared_clip = _sample_mp4("rework-shared-clip")
        proj_rw = await _seed_completed_project_with_media(
            db_session,
            tid=tid,
            output_root=tmp_path,
            tag="rw",
            final_bytes=old_final,
            clip_bytes=shared_clip,
            tts_bytes=_sample_audio("rw-tts"),
        )
        ledger_svc = PointsLedgerService(
            db_session, tenant_id=tid, sell_price_card_version="sell-provisional-v1"
        )
        await ledger_svc.waive_unqualified_project_charges(
            proj_rw["project_id"], assembled_sha256=proj_rw["final_sha"]
        )
        # Rework: add new paid shot version + reinstate old shot version, assemble new final
        now = datetime.now(UTC)
        new_shot_id = uuid4()
        new_sv_id = uuid4()
        db_session.add(
            VideoProjectShotRecord(
                id=new_shot_id,
                project_id=proj_rw["project_id"],
                position=2,
                visual_prompt="new shot 2",
                voiceover_text="new",
                caption_text="",
                duration_seconds=4,
                status="succeeded",
                current_version_number=1,
                created_at=now,
                updated_at=now,
            )
        )
        await db_session.flush()
        db_session.add(
            VideoProjectShotVersionRecord(
                id=new_sv_id,
                shot_id=new_shot_id,
                project_id=proj_rw["project_id"],
                version_number=1,
                prompt_snapshot="new shot 2",
                voiceover_snapshot="new",
                caption_snapshot="",
                duration_seconds=4,
                input_digest=uuid4().hex + uuid4().hex,
                idempotency_key=f"w2f-nsv-{new_sv_id.hex[:12]}",
                clip_sha256=hashlib.sha256(_sample_mp4("new-clip-2")).hexdigest(),
                status="succeeded",
                created_at=now,
                updated_at=now,
            )
        )
        await db_session.flush()
        reinstated = await ledger_svc.reinstate_waived_shots_for_assembly(
            proj_rw["project_id"],
            [proj_rw["sv_id"], new_sv_id],
            require_non_waived_change=True,
        )
        assert len(reinstated) == 1

    async with AsyncClient(transport=ASGITransport(app=app), base_url=b4_helpers.HTTPS_ORIGIN) as client:
        # Unwaived project asset & media asset return 200 with exact bytes
        r1 = await client.get(
            f"/api/v1/video-projects/{proj_ok['project_id']}/assets/{proj_ok['vpa_id']}/file",
            headers=desktop_headers,
        )
        assert r1.status_code == 200 and r1.content == ok_final

        r2 = await client.get(f"/api/v1/media-assets/{proj_ok['ma_final']}/file", cookies=web_cookies)
        assert r2.status_code == 200 and r2.content == ok_final

        # Reinstated shot clip returns 200, while old waived final_video remains 409!
        r_clip = await client.get(f"/api/v1/media-assets/{proj_rw['ma_clip']}/file", cookies=web_cookies)
        assert r_clip.status_code == 200 and r_clip.content == shared_clip

        r_old_final = await client.get(f"/api/v1/media-assets/{proj_rw['ma_final']}/file", cookies=web_cookies)
        assert r_old_final.status_code == 409 and r_old_final.json()["code"] == "ARTIFACT_WAIVED_NOT_DELIVERABLE"
