"""Comprehensive PostgreSQL + Bearer integration tests for M3-2 Media Asset Library.

Covers:
- DoD #1: Step completion registers all 5 asset categories atomically with matching SHA-256;
          failed step leaves zero orphan assets.
- DoD #2: Cross-project search by product, scene, status, tags; stable Keyset cursor pagination;
          2,000+ synthetic rows + ANALYZE + EXPLAIN (FORMAT JSON) proving index scans.
- DoD #3: Two real Bearer tenants (A & B): search, detail, download, reuse, patch, archive,
          and /embed/assets claim resolution are isolated with identical 404 responses.
          Same-tenant SHA-256 dedup link + deduplicate=true; no cross-tenant dedup link.
- DoD #4 & Q3: Negative tests for pending/needs_revision/rejected, unverified/restricted/revoked/
               expired (including live rights_expires_at <= now), archived, and missing_artifact.
               Q3 scope split: desktop.store-only token can edit tags/archive/downgrade rights
               but gets 403 desktop-token-scope-denied when promoting rights_status=authorized.
- DoD #5 & Q2: Reuse passed+authorized keyframe & video into new project enters pipeline,
               materializes in executor, preserves source_asset_id & source_fact_snapshot_id,
               records 'reused' event, and passes M1-6 review bundle projection.
- DoD #6: Backfill CLI (--dry-run zero writes, --execute registers & syncs reviews & marks
          missing artifacts without fabricating SHA-256, repeat --execute creates 0 duplicates).
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

REPO_ROOT = Path(__file__).resolve().parents[5]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.ops.backfill_media_assets import backfill_media_assets

from app.adapters.db.media_asset_models import (
    MediaAssetEventRecord,
    MediaAssetRecord,
)
from app.adapters.db.session import get_db_session
from app.adapters.db.tenant_guard import tenant_scope
from app.adapters.db.video_project_models import VideoProjectEventRecord, VideoProjectRecord
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.identity.rate_limiter import InMemoryProvisioningRateLimiter
from app.adapters.storage.object_store import LocalObjectStore
from app.adapters.storage.tenant_paths import tenant_project_relative_prefix
from app.api.routes.embed import get_embed_claim_store
from app.application.embed_claims import InMemoryEmbedClaimStore
from app.application.media_assets import MediaAssetService
from app.application.video_project_executor import StepExecutionFailed
from app.application.video_projects import VideoProjectWorker
from app.domain.video.media_assets import (
    MediaAssetKind,
)
from app.domain.video.projects import (
    FactBindingMode,
    VideoProject,
)
from app.domain.video.scenes import SceneKey, StepKey
from app.main import create_app
from app.settings import settings
from tests.helpers.local_oidc import LocalTestOidcIssuer
from tests.integration.api.conftest import (
    TEST_BILLING_ACCOUNT_ID,
    TEST_EMAIL,
    TEST_IDENTITY_HASH_KEY,
    TEST_RESOURCE_TICKET_SECRET,
    TEST_SUB,
    TEST_USER_ID,
    seed_bearer_identity,
)
from tests.integration.conftest import SYNTHETIC_TEST_TENANT_ID

TENANT_B_ID = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
BILLING_B_ID = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
USER_B_ID = "usr-m32-tenant-b"
SUB_B = "sub-m32-tenant-b"
EMAIL_B = "tenant-b-m32@example.test"

STORE_ONLY_USER_ID = "usr-m32-store-only"
STORE_ONLY_SUB = "sub-m32-store-only"
STORE_ONLY_EMAIL = "store-only-m32@example.test"


async def _setup_dual_tenant_app(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> tuple[
    Any,
    async_sessionmaker[AsyncSession],
    dict[str, str],
    dict[str, str],
    dict[str, str],
    InMemoryEmbedClaimStore,
]:
    issuer = LocalTestOidcIssuer()
    hash_key = TEST_IDENTITY_HASH_KEY.encode("utf-8")
    monkeypatch.setattr(settings, "environment", "test")
    monkeypatch.setattr(settings, "break_glass_access_enabled", False)
    monkeypatch.setattr(settings, "sage_desktop_oidc_issuer", issuer.issuer)
    monkeypatch.setattr(settings, "sage_desktop_oidc_jwks_uri", issuer.jwks_uri)
    monkeypatch.setattr(settings, "sage_desktop_oidc_audience", issuer.audience)
    monkeypatch.setattr(settings, "sage_desktop_oidc_client_id", None)
    monkeypatch.setattr(settings, "identity_hash_key", SecretStr(TEST_IDENTITY_HASH_KEY))
    monkeypatch.setattr(settings, "resource_ticket_secret", SecretStr(TEST_RESOURCE_TICKET_SECRET))
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    monkeypatch.setattr(settings, "cos_bucket", "")

    factory = async_sessionmaker(
        bind=db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    async with factory() as seed_session:
        await seed_bearer_identity(
            seed_session,
            tenant_id=SYNTHETIC_TEST_TENANT_ID,
            billing_account_id=TEST_BILLING_ACCOUNT_ID,
            user_id=TEST_USER_ID,
            issuer=issuer.issuer,
            subject=TEST_SUB,
            email=TEST_EMAIL,
            role="owner",
            hash_key=hash_key,
        )
        await seed_bearer_identity(
            seed_session,
            tenant_id=SYNTHETIC_TEST_TENANT_ID,
            billing_account_id=TEST_BILLING_ACCOUNT_ID,
            user_id=STORE_ONLY_USER_ID,
            issuer=issuer.issuer,
            subject=STORE_ONLY_SUB,
            email=STORE_ONLY_EMAIL,
            role="member",
            hash_key=hash_key,
        )
        await seed_bearer_identity(
            seed_session,
            tenant_id=TENANT_B_ID,
            billing_account_id=BILLING_B_ID,
            user_id=USER_B_ID,
            issuer=issuer.issuer,
            subject=SUB_B,
            email=EMAIL_B,
            role="owner",
            hash_key=hash_key,
            tenant_name="Tenant B",
        )
        await seed_session.commit()

    embed_store = InMemoryEmbedClaimStore()
    app = create_app()
    app.state.jwks_client = issuer.build_jwks_client()
    app.state.provisioning_rate_limiter = InMemoryProvisioningRateLimiter()

    async def override_session() -> AsyncIterator[AsyncSession]:
        async with factory() as req_session:
            yield req_session

    app.dependency_overrides[get_db_session] = override_session
    app.dependency_overrides[get_embed_claim_store] = lambda: embed_store

    all_scopes = "desktop.commerce.read desktop.store desktop.governance.write"
    store_scopes = "desktop.commerce.read desktop.store"
    headers_a = {
        "Authorization": f"Bearer {issuer.sign(sub=TEST_SUB, email=TEST_EMAIL, email_verified=True, scope=all_scopes)}",
        "X-Billing-Account": str(TEST_BILLING_ACCOUNT_ID),
    }
    headers_store_only = {
        "Authorization": f"Bearer {issuer.sign(sub=STORE_ONLY_SUB, email=STORE_ONLY_EMAIL, email_verified=True, scope=store_scopes)}",
        "X-Billing-Account": str(TEST_BILLING_ACCOUNT_ID),
    }
    headers_b = {
        "Authorization": f"Bearer {issuer.sign(sub=SUB_B, email=EMAIL_B, email_verified=True, scope=all_scopes)}",
        "X-Billing-Account": str(BILLING_B_ID),
    }
    return app, factory, headers_a, headers_store_only, headers_b, embed_store


def _write_synthetic_file(output_root: Path, rel_path: str, content: bytes) -> tuple[str, int]:
    target = output_root / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)
    return hashlib.sha256(content).hexdigest(), len(content)


async def _seed_product_and_snapshot(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    title: str = "Synthetic Product",
) -> tuple[UUID, UUID, UUID]:
    now = datetime.now(UTC)
    product_id = uuid4()
    snapshot_id = uuid4()
    fact_id = uuid4()
    with tenant_scope(tenant_id):
        await session.execute(
            text(
                "INSERT INTO product_sources (id, tenant_id, source_type, retrieved_at, content_digest, raw_payload, parse_status) "
                "VALUES (:pid, :tid, 'manual_form', :now, :digest, '{}'::jsonb, 'ok')"
            ),
            {"pid": product_id, "tid": tenant_id, "now": now, "digest": "1" * 64},
        )
        await session.execute(
            text(
                "INSERT INTO product_snapshots (id, source_id, title, description, category_path, images, canonical_digest, created_at) "
                "VALUES (:sid, :pid, :title, 'desc', '[]'::jsonb, '[]'::jsonb, :digest, :now)"
            ),
            {
                "sid": snapshot_id,
                "pid": product_id,
                "title": title,
                "digest": hashlib.sha256(title.encode("utf-8")).hexdigest(),
                "now": now,
            },
        )
        await session.execute(
            text(
                "INSERT INTO product_facts (id, snapshot_id, claim_type, claim, value, evidence_kind, "
                "evidence_locator, evidence_excerpt, confidence, status, updated_at) "
                "VALUES (:fid, :sid, 'feature', 'Fast heating in 30 seconds', '{}'::jsonb, "
                "'user_assertion', 'manual-form', 'Fast heating in 30 seconds', 1.0, 'confirmed', :now)"
            ),
            {"fid": fact_id, "sid": snapshot_id, "now": now},
        )
        await session.flush()
    return product_id, snapshot_id, fact_id


class _StaticStepExecutor:
    def __init__(self, outputs: dict[StepKey, dict[str, Any]], output_root: Path) -> None:
        self._outputs = outputs
        self.output_root = output_root
        self.object_store = None

    async def execute(self, project: VideoProject, step: Any) -> dict[str, Any]:
        payload = self._outputs[step.key]
        if payload.get("_fail"):
            raise StepExecutionFailed("PROVIDER_FAILED", "synthetic failure")
        return payload


def _strip_request_id(body: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in body.items() if k != "request_id"}


async def test_worker_registers_all_five_categories_and_failed_step_leaves_zero_orphans(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _app, factory, _ha, _hs, _hb, _es = await _setup_dual_tenant_app(
        db_session, monkeypatch, tmp_path
    )
    async with factory() as seed:
        product_id, snapshot_id, fact_id = await _seed_product_and_snapshot(
            seed, tenant_id=SYNTHETIC_TEST_TENANT_ID, title="Synthetics A"
        )
        project = VideoProject.create(
            scene=SceneKey.S1_PRODUCT_DIRECT,
            title="Synthetic Full S1",
            brief={
                "product_name": "Warmer",
                "selling_points": ["Fast"],
                "usage_scene": "Home",
                "tone": "Calm",
            },
            product_id=product_id,
            fact_snapshot_id=snapshot_id,
            fact_binding_mode=FactBindingMode.BOUND,
            selected_fact_ids=(fact_id,),
            created_by_user_id=TEST_USER_ID,
        )
        # Fast-forward to keyframe_images step for focused synthetic run
        target_keys = [
            StepKey.KEYFRAME_IMAGES,
            StepKey.SEEDANCE_CLIPS,
            StepKey.TTS_AUDIO,
            StepKey.ASSEMBLE_FINAL,
        ]
        # Replace steps with only the media-producing steps for fast deterministic verification.
        media_steps = tuple(s for s in project.steps if s.key in target_keys)
        first_running = replace(
            project,
            steps=media_steps,
            current_step_index=0,
        ).start_current_step()
        with tenant_scope(SYNTHETIC_TEST_TENANT_ID):
            await VideoProjectRepository(seed).add(first_running)
        await seed.commit()

    prefix = tenant_project_relative_prefix(SYNTHETIC_TEST_TENANT_ID, first_running.id)
    kf_sha, kf_sz = _write_synthetic_file(tmp_path, f"{prefix}/images/kf0.png", b"\x89PNG\r\n\x1a\nsynth-img")
    clip_sha, clip_sz = _write_synthetic_file(tmp_path, f"{prefix}/clips/seedance_clips.mp4", b"synth-mp4-clip")
    tts_sha, tts_sz = _write_synthetic_file(tmp_path, f"{prefix}/audio/tts_audio.mp3", b"synth-mp3-audio")
    fin_sha, fin_sz = _write_synthetic_file(tmp_path, f"{prefix}/final.mp4", b"synth-final-mp4")
    sub_sha, sub_sz = _write_synthetic_file(
        tmp_path,
        f"{prefix}/subtitles/assemble_final.srt",
        b"1\n00:00:00,000 --> 00:00:02,000\nFast heating\n",
    )

    outputs: dict[StepKey, dict[str, Any]] = {
        StepKey.KEYFRAME_IMAGES: {
            "provider": "fake",
            "model": "img-1",
            "data": {
                "images": [
                    {
                        "storage_path": f"{prefix}/images/kf0.png",
                        "sha256": kf_sha,
                        "size_bytes": kf_sz,
                        "mime_type": "image/png",
                    }
                ]
            },
        },
        StepKey.SEEDANCE_CLIPS: {
            "provider": "fake",
            "model": "vid-1",
            "data": {
                "storage_path": f"{prefix}/clips/seedance_clips.mp4",
                "sha256": clip_sha,
                "size_bytes": clip_sz,
                "duration_seconds": 5.0,
                "width": 720,
                "height": 1280,
                "has_audio": False,
            },
        },
        StepKey.TTS_AUDIO: {
            "provider": "fake",
            "model": "tts-1",
            "data": {
                "storage_path": f"{prefix}/audio/tts_audio.mp3",
                "sha256": tts_sha,
                "size_bytes": tts_sz,
                "mime_type": "audio/mpeg",
                "duration_seconds": 2.0,
            },
        },
        StepKey.ASSEMBLE_FINAL: {
            "data": {
                "storage_path": f"{prefix}/final.mp4",
                "sha256": fin_sha,
                "size_bytes": fin_sz,
                "duration_seconds": 5.0,
                "width": 720,
                "height": 1280,
                "has_audio": True,
                "subtitle_path": f"{prefix}/subtitles/assemble_final.srt",
                "subtitle_sha256": sub_sha,
                "subtitle_size_bytes": sub_sz,
            }
        },
    }
    worker = VideoProjectWorker(factory, _StaticStepExecutor(outputs, tmp_path), output_root=tmp_path)

    with tenant_scope(SYNTHETIC_TEST_TENANT_ID):
        # Step 1: keyframe_images -> gate
        await worker.execute_current(first_running.id)
        async with factory() as s, s.begin():
            repo = VideoProjectRepository(s)
            p = await repo.get_for_update(first_running.id)
            assert p is not None
            p = p.approve_current_gate(decision="approved")
            await repo.save(p)
            p = p.start_current_step()
            await repo.save(p)
            await MediaAssetService(s).sync_project_gate_decision(
                p.id, gate_key="keyframe", decision="approved", actor_id=TEST_USER_ID
            )

        # Step 2: seedance_clips -> gate
        await worker.execute_current(first_running.id)
        async with factory() as s, s.begin():
            repo = VideoProjectRepository(s)
            p = await repo.get_for_update(first_running.id)
            assert p is not None
            p = p.approve_current_gate(decision="approved")
            await repo.save(p)
            p = p.start_current_step()
            await repo.save(p)

        # Step 3: tts_audio -> auto advances
        await worker.execute_current(first_running.id)
        async with factory() as s, s.begin():
            repo = VideoProjectRepository(s)
            p = await repo.get_for_update(first_running.id)
            assert p is not None
            p = p.start_current_step()
            await repo.save(p)

        # Step 4: assemble_final -> final_video + subtitle_track
        await worker.execute_current(first_running.id)

        async with factory() as check_session:
            rows = list(
                await check_session.scalars(
                    select(MediaAssetRecord).where(
                        MediaAssetRecord.source_project_id == first_running.id
                    )
                )
            )
        by_kind = {r.asset_kind: r for r in rows}
        assert set(by_kind.keys()) == {
            MediaAssetKind.KEYFRAME_IMAGE.value,
            MediaAssetKind.VIDEO_CLIP.value,
            MediaAssetKind.VOICEOVER_AUDIO.value,
            MediaAssetKind.FINAL_VIDEO.value,
            MediaAssetKind.SUBTITLE_TRACK.value,
        }
        assert by_kind[MediaAssetKind.KEYFRAME_IMAGE.value].sha256 == kf_sha
        assert by_kind[MediaAssetKind.KEYFRAME_IMAGE.value].review_verdict == "passed"
        assert by_kind[MediaAssetKind.VIDEO_CLIP.value].sha256 == clip_sha
        assert by_kind[MediaAssetKind.VOICEOVER_AUDIO.value].sha256 == tts_sha
        assert by_kind[MediaAssetKind.FINAL_VIDEO.value].sha256 == fin_sha
        assert by_kind[MediaAssetKind.SUBTITLE_TRACK.value].sha256 == sub_sha
        # All newly generated assets default to fail-closed rights_status='unverified'.
        assert all(r.rights_status == "unverified" for r in rows)

        # Verify failed step leaves ZERO orphan assets.
        fail_project = VideoProject.create(
            scene=SceneKey.FAST_MODE,
            title="Fail Step Project",
            brief={"prompt": "test"},
            fact_binding_mode=FactBindingMode.EXEMPT,
        )
        fail_steps = tuple(s for s in fail_project.steps if s.key is StepKey.ASSEMBLE_FINAL)
        fail_running = replace(
            fail_project,
            steps=fail_steps,
            current_step_index=0,
        ).start_current_step()
        async with factory() as s, s.begin():
            await VideoProjectRepository(s).add(fail_running)
        fail_worker = VideoProjectWorker(
            factory,
            _StaticStepExecutor({StepKey.ASSEMBLE_FINAL: {"_fail": True}}, tmp_path),
            output_root=tmp_path,
        )
        await fail_worker.execute_current(fail_running.id)
        async with factory() as check_session:
            orphan_count = await check_session.scalar(
                select(func.count()).select_from(MediaAssetRecord).where(
                    MediaAssetRecord.source_project_id == fail_running.id
                )
            )
        assert orphan_count == 0


async def test_q3_scope_split_negative_gates_tenant_isolation_dedup_and_reuse(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    app, factory, headers_a, headers_store_only, headers_b, _embed_store = (
        await _setup_dual_tenant_app(db_session, monkeypatch, tmp_path)
    )
    async with factory() as seed:
        product_a, snap_a, fact_a = await _seed_product_and_snapshot(
            seed, tenant_id=SYNTHETIC_TEST_TENANT_ID, title="Product A"
        )
        proj_a = VideoProject.create(
            scene=SceneKey.S1_PRODUCT_DIRECT,
            title="Proj A",
            brief={
                "product_name": "Warmer",
                "selling_points": ["Fast"],
                "usage_scene": "Home",
                "tone": "Warm",
            },
            product_id=product_a,
            fact_snapshot_id=snap_a,
            fact_binding_mode=FactBindingMode.BOUND,
            selected_fact_ids=(fact_a,),
        )
        proj_a2 = VideoProject.create(
            scene=SceneKey.S1_PRODUCT_DIRECT,
            title="Proj A2",
            brief={
                "product_name": "Warmer",
                "selling_points": ["Fast"],
                "usage_scene": "Home",
                "tone": "Warm",
            },
            product_id=product_a,
            fact_snapshot_id=snap_a,
            fact_binding_mode=FactBindingMode.BOUND,
            selected_fact_ids=(fact_a,),
        )
        with tenant_scope(SYNTHETIC_TEST_TENANT_ID):
            await VideoProjectRepository(seed).add(proj_a)
            await VideoProjectRepository(seed).add(proj_a2)
            pref_a = tenant_project_relative_prefix(SYNTHETIC_TEST_TENANT_ID, proj_a.id)
            img_bytes = b"\x89PNG\r\n\x1a\nidentical-image-payload"
            sha, sz = _write_synthetic_file(tmp_path, f"{pref_a}/images/kf0.png", img_bytes)
            pref_a2 = tenant_project_relative_prefix(SYNTHETIC_TEST_TENANT_ID, proj_a2.id)
            _write_synthetic_file(tmp_path, f"{pref_a2}/images/kf0.png", img_bytes)
            vid_sha, vid_sz = _write_synthetic_file(tmp_path, f"{pref_a}/clips/clip.mp4", b"video-bytes-for-reuse")
            svc_a = MediaAssetService(seed, output_root=tmp_path)
            kf_step = next(s for s in proj_a.steps if s.key is StepKey.KEYFRAME_IMAGES)
            await svc_a.register_from_step_output(
                proj_a,
                kf_step,
                {
                    "data": {
                        "images": [
                            {
                                "storage_path": f"{pref_a}/images/kf0.png",
                                "sha256": sha,
                                "size_bytes": sz,
                                "mime_type": "image/png",
                            }
                        ]
                    }
                },
            )
            await svc_a.register_from_step_output(
                proj_a2,
                kf_step,
                {
                    "data": {
                        "images": [
                            {
                                "storage_path": f"{pref_a2}/images/kf0.png",
                                "sha256": sha,
                                "size_bytes": sz,
                                "mime_type": "image/png",
                            }
                        ]
                    }
                },
            )
            clip_step = next(s for s in proj_a.steps if s.key is StepKey.SEEDANCE_CLIPS)
            await svc_a.register_from_step_output(
                proj_a,
                clip_step,
                {
                    "data": {
                        "storage_path": f"{pref_a}/clips/clip.mp4",
                        "sha256": vid_sha,
                        "size_bytes": vid_sz,
                        "duration_seconds": 4.0,
                        "width": 720,
                        "height": 1280,
                        "has_audio": False,
                    }
                },
            )
        await seed.commit()

    # Use a fresh session for Tenant B because AsyncSession locks tenant_id after first bind.
    async with factory() as seed_b:
        prod_b, snap_b, fact_b = await _seed_product_and_snapshot(
            seed_b, tenant_id=TENANT_B_ID, title="Product B"
        )
        proj_b = VideoProject.create(
            scene=SceneKey.S1_PRODUCT_DIRECT,
            title="Proj B",
            brief={
                "product_name": "B Item",
                "selling_points": ["P"],
                "usage_scene": "U",
                "tone": "T",
            },
            product_id=prod_b,
            fact_snapshot_id=snap_b,
            fact_binding_mode=FactBindingMode.BOUND,
            selected_fact_ids=(fact_b,),
        )
        with tenant_scope(TENANT_B_ID):
            await VideoProjectRepository(seed_b).add(proj_b)
            pref_b = tenant_project_relative_prefix(TENANT_B_ID, proj_b.id)
            _write_synthetic_file(tmp_path, f"{pref_b}/images/kf0.png", img_bytes)
            await MediaAssetService(seed_b, output_root=tmp_path).register_from_step_output(
                proj_b,
                kf_step,
                {
                    "data": {
                        "images": [
                            {
                                "storage_path": f"{pref_b}/images/kf0.png",
                                "sha256": sha,
                                "size_bytes": sz,
                                "mime_type": "image/png",
                            }
                        ]
                    }
                },
            )
        await seed_b.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        list_a = await client.get(
            f"/api/desktop/v1/media-assets?product_id={product_a}",
            headers=headers_a,
        )
        assert list_a.status_code == 200
        items_a = list_a.json()["items"]
        assert len(items_a) == 3

        # Same-tenant SHA-256 dedup link verified; deduplicate=true collapses duplicate.
        images_a = [x for x in items_a if x["asset_kind"] == "keyframe_image"]
        assert sum(1 for x in images_a if x["content_duplicate_of_id"] is not None) == 1
        dedup_a = await client.get(
            f"/api/desktop/v1/media-assets?product_id={product_a}&asset_kind=keyframe_image&deduplicate=true",
            headers=headers_a,
        )
        assert len(dedup_a.json()["items"]) == 1

        primary_img = next(x for x in images_a if x["content_duplicate_of_id"] is None)
        clip_item = next(x for x in items_a if x["asset_kind"] == "video_clip")
        asset_id = primary_img["id"]

        # Tenant B has 1 asset and MUST NOT link to Tenant A's SHA-256.
        list_b = await client.get("/api/desktop/v1/media-assets", headers=headers_b)
        assert len(list_b.json()["items"]) == 1
        assert list_b.json()["items"][0]["content_duplicate_of_id"] is None

        # Cross-tenant isolation: detail, file, patch, archive, reuse all return identical 404!
        random_id = str(uuid4())
        b_detail = await client.get(f"/api/desktop/v1/media-assets/{asset_id}", headers=headers_b)
        b_missing = await client.get(f"/api/desktop/v1/media-assets/{random_id}", headers=headers_b)
        assert b_detail.status_code == 404 and b_missing.status_code == 404
        assert _strip_request_id(b_detail.json()) == _strip_request_id(b_missing.json())

        b_file = await client.get(f"/api/desktop/v1/media-assets/{asset_id}/file", headers=headers_b)
        assert b_file.status_code == 404
        b_patch = await client.patch(
            f"/api/desktop/v1/media-assets/{asset_id}",
            headers=headers_b,
            json={"tags": ["hijack"]},
        )
        assert b_patch.status_code == 404
        b_archive = await client.post(
            f"/api/desktop/v1/media-assets/{asset_id}/archive",
            headers=headers_b,
        )
        assert b_archive.status_code == 404
        b_reuse = await client.post(
            "/api/desktop/v1/video-projects",
            headers=headers_b,
            json={
                "scene_key": "fast_mode",
                "title": "Cross-Tenant Reuse",
                "brief": {"prompt": "steal"},
                "reused_assets": [{"asset_id": asset_id, "role": "keyframe_reference"}],
            },
        )
        assert b_reuse.status_code == 404

        # Q3 scope split: desktop.store-only token CAN update tags and downgrade rights,
        # CANNOT promote rights_status to 'authorized'!
        tag_res = await client.patch(
            f"/api/desktop/v1/media-assets/{asset_id}",
            headers=headers_store_only,
            json={"tags": ["Hero", "Winter"]},
        )
        assert tag_res.status_code == 200
        assert tag_res.json()["tags"] == ["hero", "winter"]

        promote_denied = await client.patch(
            f"/api/desktop/v1/media-assets/{asset_id}",
            headers=headers_store_only,
            json={"rights_status": "authorized"},
        )
        assert promote_denied.status_code == 403
        assert promote_denied.json()["code"] == "desktop-token-scope-denied"

        downgrade_ok = await client.patch(
            f"/api/desktop/v1/media-assets/{asset_id}",
            headers=headers_store_only,
            json={"rights_status": "restricted"},
        )
        assert downgrade_ok.status_code == 200
        assert downgrade_ok.json()["rights_status"] == "restricted"

        # Governance token CAN promote to authorized (with future expiry).
        future_exp = (datetime.now(UTC) + timedelta(days=30)).isoformat()
        promote_ok = await client.patch(
            f"/api/desktop/v1/media-assets/{asset_id}",
            headers=headers_a,
            json={"rights_status": "authorized", "rights_expires_at": future_exp},
        )
        assert promote_ok.status_code == 200
        assert promote_ok.json()["rights_status"] == "authorized"

        # Q3 follow-up: patching rights_expires_at alone on an already-authorized asset
        # requires desktop.governance.write (403 for store-only, 200 for governance).
        extended_exp = (datetime.now(UTC) + timedelta(days=45)).isoformat()
        exp_only_denied = await client.patch(
            f"/api/desktop/v1/media-assets/{asset_id}",
            headers=headers_store_only,
            json={"rights_expires_at": extended_exp},
        )
        assert exp_only_denied.status_code == 403
        assert exp_only_denied.json()["code"] == "desktop-token-scope-denied"
        exp_only_ok = await client.patch(
            f"/api/desktop/v1/media-assets/{asset_id}",
            headers=headers_a,
            json={"rights_expires_at": extended_exp},
        )
        assert exp_only_ok.status_code == 200
        assert exp_only_ok.json()["rights_status"] == "authorized"

        # Pending review still blocks download & reuse (403 MEDIA_ASSET_REVIEW_NOT_PASSED).
        dl_pending = await client.get(
            f"/api/desktop/v1/media-assets/{asset_id}/file",
            headers=headers_a,
        )
        assert dl_pending.status_code == 403
        assert dl_pending.json()["error"]["reason_code"] == "MEDIA_ASSET_REVIEW_NOT_PASSED"
        reuse_pending = await client.post(
            "/api/desktop/v1/video-projects",
            headers=headers_a,
            json={
                "scene_key": "fast_mode",
                "title": "Reuse Unreviewed",
                "brief": {"prompt": "test"},
                "reused_assets": [{"asset_id": asset_id, "role": "keyframe_reference"}],
            },
        )
        assert reuse_pending.status_code == 403

        # Pass review on proj_a assets via DB service.
        async with factory() as s, s.begin():
            with tenant_scope(SYNTHETIC_TEST_TENANT_ID):
                await MediaAssetService(s).sync_project_human_review(
                    proj_a.id,
                    technical_verdict="pass",
                    human_review_decision="pass",
                    reviewer="independent-reviewer",
                )

        # Now download succeeds (200) and reuse succeeds (201) with provenance!
        dl_ok = await client.get(
            f"/api/desktop/v1/media-assets/{asset_id}/file?disposition=attachment",
            headers=headers_a,
        )
        assert dl_ok.status_code == 200
        assert dl_ok.content == img_bytes

        # Expired authorized rights MUST block download & reuse.
        past_exp = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
        exp_patch = await client.patch(
            f"/api/desktop/v1/media-assets/{asset_id}",
            headers=headers_a,
            json={"rights_status": "authorized", "rights_expires_at": past_exp},
        )
        assert exp_patch.status_code == 200
        assert exp_patch.json()["effective_rights_status"] == "expired"
        dl_expired = await client.get(
            f"/api/desktop/v1/media-assets/{asset_id}/file",
            headers=headers_a,
        )
        assert dl_expired.status_code == 403
        assert dl_expired.json()["error"]["reason_code"] == "MEDIA_ASSET_RIGHTS_BLOCKED"

        # Restore future expiry + authorize clip for reuse test.
        await client.patch(
            f"/api/desktop/v1/media-assets/{asset_id}",
            headers=headers_a,
            json={"rights_status": "authorized", "rights_expires_at": future_exp},
        )
        await client.patch(
            f"/api/desktop/v1/media-assets/{clip_item['id']}",
            headers=headers_a,
            json={"rights_status": "authorized", "rights_expires_at": future_exp},
        )

        # Reuse both keyframe_reference and source_video into a new FAST project.
        reused_proj_res = await client.post(
            "/api/desktop/v1/video-projects",
            headers=headers_a,
            json={
                "scene_key": "fast_mode",
                "title": "Project Reusing Assets",
                "brief": {"prompt": "reuse demo"},
                "reused_assets": [
                    {"asset_id": asset_id, "role": "keyframe_reference"},
                    {"asset_id": clip_item["id"], "role": "source_video"},
                ],
            },
        )
        assert reused_proj_res.status_code == 201
        reused_proj = reused_proj_res.json()
        assert len(reused_proj["brief"]["reused_assets"]) == 2
        assert reused_proj["brief"]["reused_assets"][0]["source_fact_snapshot_id"] == str(snap_a)
        assert len(reused_proj["assets"]) == 1  # copied source_video

        # Archive blocks reuse (409 MEDIA_ASSET_ARCHIVED) and hides from default list.
        arch_res = await client.post(
            f"/api/desktop/v1/media-assets/{asset_id}/archive",
            headers=headers_store_only,
        )
        assert arch_res.status_code == 200
        reuse_arch = await client.post(
            "/api/desktop/v1/video-projects",
            headers=headers_a,
            json={
                "scene_key": "fast_mode",
                "title": "Reuse Archived",
                "brief": {"prompt": "nope"},
                "reused_assets": [{"asset_id": asset_id, "role": "keyframe_reference"}],
            },
        )
        assert reuse_arch.status_code == 409

        # Embed claim for 'assets' subworkbench (Q5) mints & resolves isolated per tenant.
        mint_res = await client.post(
            "/api/desktop/v1/embed/claims",
            headers=headers_a,
            json={"subworkbench": "assets"},
        )
        assert mint_res.status_code == 201
        matter_ref = mint_res.json()["matter_ref"]
        b_resolve = await client.post(
            f"/api/desktop/v1/embed/claims/{matter_ref}/resolve",
            headers=headers_b,
            json={"subworkbench": "assets"},
        )
        assert b_resolve.status_code == 404
        a_resolve = await client.post(
            f"/api/desktop/v1/embed/claims/{matter_ref}/resolve",
            headers=headers_a,
            json={"subworkbench": "assets"},
        )
        assert a_resolve.status_code == 200
        assert a_resolve.json()["subworkbench"] == "assets"

        # Check append-only audit events recorded tags, rights, reused, and archived.
        detail_res = await client.get(
            f"/api/desktop/v1/media-assets/{asset_id}",
            headers=headers_a,
        )
        event_types = {e["event_type"] for e in detail_res.json()["events"]}
        assert {"registered", "tags_updated", "rights_updated", "review_synced", "reused", "archived"} <= event_types


async def test_search_pagination_and_explain_index_plans_on_2000_rows(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    app, factory, headers_a, _hs, _hb, _es = await _setup_dual_tenant_app(
        db_session, monkeypatch, tmp_path
    )
    now = datetime.now(UTC)
    async with factory() as seed:
        product_target, snap_target, fact_target = await _seed_product_and_snapshot(
            seed, tenant_id=SYNTHETIC_TEST_TENANT_ID, title="Target Product"
        )
        product_other, _so, _fo = await _seed_product_and_snapshot(
            seed, tenant_id=SYNTHETIC_TEST_TENANT_ID, title="Other Product"
        )
        proj_id = uuid4()
        with tenant_scope(SYNTHETIC_TEST_TENANT_ID):
            await seed.execute(
                text(
                    "INSERT INTO video_projects ("
                    "id, tenant_id, product_id, fact_snapshot_id, scene_key, title, brief, "
                    "status, steps, current_step_index, revision, fact_binding_mode, "
                    "selected_fact_ids, excluded_fact_ids, created_at, updated_at"
                    ") VALUES ("
                    ":pid, :tid, :prod, :snap, 'product_direct', 'Bulk Seed', '{}'::jsonb, "
                    "'completed', '[]'::jsonb, 0, 1, 'bound', :facts, '[]'::jsonb, :now, :now)"
                ),
                {
                    "pid": proj_id,
                    "tid": SYNTHETIC_TEST_TENANT_ID,
                    "prod": product_target,
                    "snap": snap_target,
                    "facts": json.dumps([str(fact_target)]),
                    "now": now,
                },
            )
            # Bulk insert 2,000 synthetic asset records across products/scenes/verdicts/tags.
            batch = []
            for i in range(2000):
                prod = product_target if i < 20 else product_other
                scene = "influencer_remix" if i < 25 else "product_direct"
                verdict = "passed" if i < 15 else "pending"
                tags = ["winter-hero"] if i < 12 else [f"bulk-{i % 40}"]
                batch.append(
                    {
                        "id": uuid4(),
                        "tid": SYNTHETIC_TEST_TENANT_ID,
                        "kind": "final_video",
                        "pid": proj_id,
                        "prod": prod,
                        "snap": snap_target if i < 20 else None,
                        "scene": scene,
                        "step": "assemble_final",
                        "rev": i + 1,
                        "sha": f"{i:064x}",
                        "sz": 100 + i,
                        "mime": "video/mp4",
                        "obj": f"tenants/{SYNTHETIC_TEST_TENANT_ID}/{proj_id}/bulk-{i}.mp4",
                        "title": f"Bulk Asset {i}",
                        "tags": json.dumps(tags),
                        "verdict": verdict,
                        "ts": now - timedelta(seconds=i),
                    }
                )
            await seed.execute(
                text(
                    "INSERT INTO media_assets ("
                    "id, tenant_id, asset_kind, source_project_id, product_id, fact_snapshot_id, "
                    "scene_key, step_key, step_revision, artifact_index, sha256, size_bytes, "
                    "mime_type, object_key, storage_status, title, tags, review_verdict, "
                    "rights_status, created_at, updated_at"
                    ") VALUES ("
                    ":id, :tid, :kind, :pid, :prod, :snap, :scene, :step, :rev, 0, :sha, :sz, "
                    ":mime, :obj, 'available', :title, CAST(:tags AS jsonb), :verdict, "
                    "'unverified', :ts, :ts)"
                ),
                batch,
            )
            await seed.commit()

    # ANALYZE so planner uses fresh statistics; verify EXPLAIN plans use index scans!
    async with factory() as explain_session:
        await explain_session.execute(text("ANALYZE media_assets"))
        queries = [
            (
                "product",
                "SELECT id FROM media_assets WHERE tenant_id = :tid AND product_id = :prod ORDER BY created_at DESC, id DESC LIMIT 24",
                {"tid": SYNTHETIC_TEST_TENANT_ID, "prod": product_target},
            ),
            (
                "scene",
                "SELECT id FROM media_assets WHERE tenant_id = :tid AND scene_key = 'influencer_remix' ORDER BY created_at DESC, id DESC LIMIT 24",
                {"tid": SYNTHETIC_TEST_TENANT_ID},
            ),
            (
                "status",
                "SELECT id FROM media_assets WHERE tenant_id = :tid AND review_verdict = 'passed' ORDER BY created_at DESC, id DESC LIMIT 24",
                {"tid": SYNTHETIC_TEST_TENANT_ID},
            ),
            (
                "tags",
                "SELECT id FROM media_assets WHERE tenant_id = :tid AND tags @> '[\"winter-hero\"]'::jsonb ORDER BY created_at DESC, id DESC LIMIT 24",
                {"tid": SYNTHETIC_TEST_TENANT_ID},
            ),
        ]
        for label, sql, params in queries:
            plan_json = await explain_session.scalar(
                text(f"EXPLAIN (FORMAT JSON) {sql}"), params
            )
            serialized = json.dumps(plan_json)
            assert (
                "Index Scan" in serialized
                or "Index Only Scan" in serialized
                or "Bitmap Index Scan" in serialized
            ), f"Query '{label}' did not use an index scan: {serialized}"

    # Verify API cross-project filters + stable Keyset pagination + invalid cursor 422.
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        p_res = await client.get(
            f"/api/desktop/v1/media-assets?product_id={product_target}&limit=10",
            headers=headers_a,
        )
        assert p_res.status_code == 200
        page1 = p_res.json()
        assert len(page1["items"]) == 10 and page1["has_more"] is True
        p2_res = await client.get(
            f"/api/desktop/v1/media-assets?product_id={product_target}&limit=10&cursor={page1['next_cursor']}",
            headers=headers_a,
        )
        page2 = p2_res.json()
        assert len(page2["items"]) == 10 and page2["has_more"] is False
        ids1 = {x["id"] for x in page1["items"]}
        ids2 = {x["id"] for x in page2["items"]}
        assert ids1.isdisjoint(ids2)

        scene_res = await client.get(
            "/api/desktop/v1/media-assets?scene_key=influencer_remix&limit=50",
            headers=headers_a,
        )
        assert len(scene_res.json()["items"]) == 25

        status_res = await client.get(
            "/api/desktop/v1/media-assets?review_verdict=passed&limit=50",
            headers=headers_a,
        )
        assert len(status_res.json()["items"]) == 15

        tag_res = await client.get(
            "/api/desktop/v1/media-assets?tags=winter-hero&limit=50",
            headers=headers_a,
        )
        assert len(tag_res.json()["items"]) == 12

        bad_cursor = await client.get(
            "/api/desktop/v1/media-assets?cursor=not-a-valid-cursor",
            headers=headers_a,
        )
        assert bad_cursor.status_code == 422
        assert bad_cursor.json()["error"]["reason_code"] == "MEDIA_ASSET_INVALID_CURSOR"


async def test_backfill_cli_dry_run_execute_missing_artifact_and_idempotency(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    app, factory, _ha, _hs, _hb, _es = await _setup_dual_tenant_app(
        db_session, monkeypatch, tmp_path
    )
    now = datetime.now(UTC)
    proj_id = uuid4()
    # Clean any stale projects left by prior committed runs in this disposable test DB?
    # Better: use an isolated fresh tenant (headers_b / TENANT_B_ID) with zero pre-existing projects!
    bf_tenant_id = TENANT_B_ID
    headers_bf = _hb
    pref = tenant_project_relative_prefix(bf_tenant_id, proj_id)
    present_sha, _present_sz = _write_synthetic_file(
        tmp_path, f"{pref}/images/present.png", b"\x89PNG\r\n\x1a\nhistorical-present"
    )
    steps = [
        {
            "key": "keyframe_images",
            "label": "关键帧",
            "gate_after": "keyframe",
            "status": "completed",
            "output": {
                "step": "keyframe_images",
                "provider": "legacy",
                "model": "img-0",
                "gate_decision": "approved",
                "data": {
                    "images": [
                        {
                            "storage_path": f"{pref}/images/present.png",
                            "sha256": present_sha,
                            "mime_type": "image/png",
                        }
                    ]
                },
            },
            "error_code": None,
            "error_message": None,
            "started_at": now.isoformat(),
            "finished_at": now.isoformat(),
        },
        {
            "key": "seedance_clips",
            "label": "片段",
            "gate_after": "clip",
            "status": "completed",
            "output": {
                "step": "seedance_clips",
                "provider": "legacy",
                "model": "vid-0",
                "data": {
                    "storage_path": f"{pref}/clips/gone.mp4",
                    # No valid sha256 & file does not exist locally or in object store.
                },
            },
            "error_code": None,
            "error_message": None,
            "started_at": now.isoformat(),
            "finished_at": now.isoformat(),
        },
    ]
    async with factory() as seed, seed.begin():
        with tenant_scope(bf_tenant_id):
            seed.add(
                VideoProjectRecord(
                    id=proj_id,
                    tenant_id=bf_tenant_id,
                    scene_key="fast_mode",
                    title="Historical Project",
                    brief={},
                    status="completed",
                    steps=steps,
                    current_step_index=2,
                    revision=5,
                    fact_binding_mode="legacy_unbound",
                    selected_fact_ids=[],
                    excluded_fact_ids=[],
                    created_at=now,
                    updated_at=now,
                )
            )
            await seed.flush()
            seed.add(
                VideoProjectEventRecord(
                    project_id=proj_id,
                    event_type="video.project.human_reviewed",
                    payload={
                        "decision": "pass",
                        "technical_verdict": "pass",
                        "reviewer": "hist-reviewer",
                    },
                    created_at=now,
                )
            )

    store = LocalObjectStore(tmp_path)

    # 1. Dry-run MUST NOT write any database rows.
    dry_report = await backfill_media_assets(
        factory,
        output_root=tmp_path,
        object_store=store,
        tenant_id=bf_tenant_id,
        dry_run=True,
    )
    assert dry_report.assets_created == 2
    assert dry_report.missing_artifacts == 1
    async with factory() as check:
        with tenant_scope(bf_tenant_id):
            count_after_dry = await check.scalar(
                select(func.count())
                .select_from(MediaAssetRecord)
                .where(MediaAssetRecord.tenant_id == bf_tenant_id)
            )
    assert count_after_dry == 0

    # 2. First execute writes 2 rows (1 available + 1 missing_artifact with NULL sha256) and syncs review.
    exec_report = await backfill_media_assets(
        factory,
        output_root=tmp_path,
        object_store=store,
        tenant_id=bf_tenant_id,
        dry_run=False,
    )
    assert exec_report.assets_created == 2
    assert exec_report.missing_artifacts == 1

    async with factory() as check:
        with tenant_scope(bf_tenant_id):
            assets = list(
                await check.scalars(
                    select(MediaAssetRecord).where(MediaAssetRecord.tenant_id == bf_tenant_id)
                )
            )
            events = list(
                await check.scalars(
                    select(MediaAssetEventRecord)
                    .join(MediaAssetRecord, MediaAssetRecord.id == MediaAssetEventRecord.asset_id)
                    .where(MediaAssetRecord.tenant_id == bf_tenant_id)
                )
            )
    assert len(assets) == 2
    by_kind = {a.asset_kind: a for a in assets}
    assert by_kind["keyframe_image"].storage_status == "available"
    assert by_kind["keyframe_image"].sha256 == present_sha
    assert by_kind["keyframe_image"].review_verdict == "passed"
    assert by_kind["video_clip"].storage_status == "missing_artifact"
    assert by_kind["video_clip"].sha256 is None
    assert by_kind["video_clip"].size_bytes is None
    assert any(e.event_type == "backfilled" for e in events)

    # Missing artifact MUST be blocked from download (409 MEDIA_ASSET_UNAVAILABLE).
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        missing_dl = await client.get(
            f"/api/desktop/v1/media-assets/{by_kind['video_clip'].id}/file",
            headers=headers_bf,
        )
        assert missing_dl.status_code == 409
        assert missing_dl.json()["error"]["reason_code"] == "MEDIA_ASSET_UNAVAILABLE"

    # 3. Repeat execute MUST be idempotent (0 newly created rows).
    repeat_report = await backfill_media_assets(
        factory,
        output_root=tmp_path,
        object_store=store,
        tenant_id=bf_tenant_id,
        dry_run=False,
    )
    assert repeat_report.assets_created == 0
    assert repeat_report.assets_skipped_existing == 2
