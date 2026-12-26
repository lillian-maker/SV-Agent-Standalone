from __future__ import annotations

import asyncio
import hashlib
import os
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.adapters.db.models import (
    JobRecord,
    ProductFactRecord,
    ProductSnapshotRecord,
    ProductSourceRecord,
    ScriptGenerationRecord,
    ScriptVersionRecord,
)
from app.adapters.db.tenant_guard import tenant_scope
from app.adapters.db.video_generation_models import VideoGenerationRecord
from app.adapters.db.video_project_models import VideoProjectAssetRecord
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.application.generations import FactsNotReadyError, GenerationWorker
from app.domain.scripts.models import ScriptDraft
from app.domain.scripts.patterns import compile_pattern
from app.domain.video.projects import VideoStepStatus
from app.domain.video.scenes import StepKey
from app.ports.script_provider import ScriptGenerationRequest
from app.settings import settings
from tests.integration.conftest import SYNTHETIC_TEST_TENANT_ID


class _UnusedScriptProvider:
    async def generate(self, _request: ScriptGenerationRequest) -> ScriptDraft:
        raise AssertionError("provider should not be invoked")


def _minimal_draft(snapshot_id: UUID, fact_id: UUID) -> ScriptDraft:
    return ScriptDraft.model_validate(
        {
            "target_duration_seconds": 15,
            "language": "en",
            "audience": "general",
            "snapshot_id": str(snapshot_id),
            "phases": [
                {"key": "hook", "start_seconds": 0, "end_seconds": 5, "purpose": "Open"},
                {"key": "proof", "start_seconds": 5, "end_seconds": 10, "purpose": "Show"},
                {"key": "cta", "start_seconds": 10, "end_seconds": 15, "purpose": "Close"},
            ],
            "shots": [
                {
                    "start_seconds": 0,
                    "end_seconds": 5,
                    "phase_key": "hook",
                    "role": "hook",
                    "visual": "Bottle on table",
                    "action": "Hold bottle",
                    "voiceover": "Fast bottle warming.",
                    "caption": "Fast warming",
                    "product_claims": ["fast heating"],
                    "supported_fact_ids": [str(fact_id)],
                    "acceptance_shot": "Clear bottle",
                },
                {
                    "start_seconds": 5,
                    "end_seconds": 10,
                    "phase_key": "proof",
                    "role": "proof",
                    "visual": "Timer shown",
                    "action": "Pour water",
                    "voiceover": "Heats in ninety seconds.",
                    "caption": "90 seconds",
                    "product_claims": ["fast heating"],
                    "supported_fact_ids": [str(fact_id)],
                    "acceptance_shot": "Clear timer",
                },
                {
                    "start_seconds": 10,
                    "end_seconds": 15,
                    "phase_key": "cta",
                    "role": "cta",
                    "visual": "Final frame",
                    "action": "Smile",
                    "voiceover": "Check details today.",
                    "caption": "Learn more",
                    "product_claims": [],
                    "supported_fact_ids": [],
                    "acceptance_shot": "Clean end card",
                },
            ],
            "titles": ["Fast Warmer"],
            "tags": ["baby"],
            "shooting_list": ["Bottle"],
        }
    )


async def test_save_result_rejects_fact_downgraded_concurrently_inside_lock() -> None:
    conc_url = os.environ["SV_CONCURRENCY_TEST_DATABASE_URL"]
    engine = create_async_engine(conc_url)
    session_factory = async_sessionmaker(bind=engine, expire_on_commit=False)

    source_id = uuid4()
    snapshot_id = uuid4()
    fact_id = uuid4()
    generation_id = uuid4()
    job_id = uuid4()
    now = datetime.now(UTC)

    pattern = compile_pattern("problem_solution", duration_seconds=15, language="en")
    try:
        with tenant_scope(SYNTHETIC_TEST_TENANT_ID):
            async with session_factory() as seed, seed.begin():
                seed.add(
                    ProductSourceRecord(
                        id=source_id,
                        tenant_id=SYNTHETIC_TEST_TENANT_ID,
                        source_type="manual",
                        source_url=None,
                        retrieved_at=now,
                        content_digest="a" * 64,
                        raw_payload={"title": "Concurrency Test Product"},
                        parse_status="parsed",
                        error_code=None,
                    )
                )
                await seed.flush()
                seed.add(
                    ProductSnapshotRecord(
                        id=snapshot_id,
                        source_id=source_id,
                        title="Concurrency Test Product",
                        description="Spec",
                        category_path=[],
                        images=[],
                        price_amount=Decimal("19.99"),
                        price_currency="USD",
                        canonical_digest="b" * 64,
                        created_at=now,
                    )
                )
                await seed.flush()
                seed.add(
                    ProductFactRecord(
                        id=fact_id,
                        snapshot_id=snapshot_id,
                        claim_type="feature",
                        claim="fast heating",
                        value={"seconds": 90},
                        evidence_kind="user_assertion",
                        evidence_locator="manual-form",
                        evidence_excerpt="spec sheet",
                        confidence=Decimal("1.0000"),
                        status="confirmed",
                        updated_at=now,
                    )
                )
                seed.add(
                    ScriptGenerationRecord(
                        id=generation_id,
                        snapshot_id=snapshot_id,
                        selected_fact_ids=[str(fact_id)],
                        excluded_fact_ids=[],
                        configuration={
                            "target_duration_seconds": 15,
                            "language": "en",
                            "audience": "general",
                            "pattern_definition": pattern.model_dump(mode="json"),
                        },
                        pattern_key=pattern.key,
                        pattern_version=pattern.version,
                        provider="deterministic",
                        model="deterministic-v1",
                        prompt_contract_version="v1",
                        input_digest="c" * 64,
                        created_at=now,
                    )
                )
                await seed.flush()
                seed.add(
                    JobRecord(
                        id=job_id,
                        tenant_id=SYNTHETIC_TEST_TENANT_ID,
                        job_type="script_generation",
                        idempotency_key=f"conc-tech-021-{job_id}",
                        state="validating",
                        input_digest="d" * 64,
                        attempt_count=1,
                        result_id=generation_id,
                        created_at=now,
                    )
                )

            worker = GenerationWorker(session_factory, _UnusedScriptProvider())
            draft = _minimal_draft(snapshot_id, fact_id)

            locker_holding = asyncio.Event()
            release_locker = asyncio.Event()

            async def _downgrade_fact() -> None:
                async with session_factory() as conn2, conn2.begin():
                    await conn2.execute(
                        select(ProductFactRecord.id)
                        .where(ProductFactRecord.id == fact_id)
                        .with_for_update()
                    )
                    locker_holding.set()
                    await release_locker.wait()
                    await conn2.execute(
                        text(
                            "UPDATE product_facts SET status = 'rejected' "
                            "WHERE id = :fid"
                        ),
                        {"fid": fact_id},
                    )

            downgrade_task = asyncio.create_task(_downgrade_fact())
            await locker_holding.wait()

            save_task = asyncio.create_task(
                worker._save_result(job_id, draft, attempt_token=1)
            )
            # Let _save_result block on the product_facts row lock before committing downgrade.
            await asyncio.sleep(0.15)
            release_locker.set()
            await downgrade_task

            with pytest.raises(FactsNotReadyError):
                await save_task

            async with session_factory() as verify:
                versions = list(
                    await verify.scalars(
                        select(ScriptVersionRecord).where(
                            ScriptVersionRecord.generation_id == generation_id
                        )
                    )
                )
                assert versions == []
    finally:
        await engine.dispose()


async def test_downloads_reject_symlink_escape_and_cross_tenant_paths(
    client: AsyncClient,
    db_session: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_root = tmp_path / "projects"
    video_root = tmp_path / "videos"
    outside_secret = tmp_path / "outside-secret.mp4"
    outside_secret.write_bytes(b"SECRET-OUTSIDE-CONTENT")

    other_tenant = uuid4()
    other_dir = project_root / "tenants" / str(other_tenant) / "motion-references"
    other_dir.mkdir(parents=True, exist_ok=True)
    other_secret = other_dir / "other-secret.mp4"
    other_secret.write_bytes(b"OTHER-TENANT-SECRET")

    monkeypatch.setattr(settings, "video_project_output_dir", str(project_root))
    monkeypatch.setattr(settings, "video_output_dir", str(video_root))
    monkeypatch.setattr(settings, "legacy_tenant_id", None)
    monkeypatch.setattr(settings, "cos_bucket", "")
    monkeypatch.setattr(settings, "cos_region", "")
    monkeypatch.setattr(settings, "cos_secret_id", None)
    monkeypatch.setattr(settings, "cos_secret_key", None)

    # 1. Symlink escape in motion-references (outside root & cross-tenant).
    motion_dir = project_root / "tenants" / str(SYNTHETIC_TEST_TENANT_ID) / "motion-references"
    motion_dir.mkdir(parents=True, exist_ok=True)
    (motion_dir / "escape-root.mp4").symlink_to(outside_secret)
    (motion_dir / "escape-tenant.mp4").symlink_to(other_secret)

    resp_mr_root = await client.get("/api/v1/video-projects/motion-references/escape-root.mp4")
    assert resp_mr_root.status_code == 404
    resp_mr_tenant = await client.get("/api/v1/video-projects/motion-references/escape-tenant.mp4")
    assert resp_mr_tenant.status_code == 404

    # 2. Symlink escape & cross-tenant path on project asset + project artifact.
    now = datetime.now(UTC)
    project_id = uuid4()
    asset_id = uuid4()
    proj_dir = project_root / "tenants" / str(SYNTHETIC_TEST_TENANT_ID) / str(project_id)
    proj_dir.mkdir(parents=True, exist_ok=True)
    (proj_dir / "escape-asset.mp4").symlink_to(outside_secret)
    (proj_dir / "escape-final.mp4").symlink_to(other_secret)

    repo = VideoProjectRepository(db_session)
    from app.domain.video.projects import FactBindingMode, VideoProject
    from app.domain.video.scenes import SceneKey

    base = VideoProject.create(
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="Symlink Test",
        brief={
            "product_name": "Bottle Warmer",
            "selling_points": ["fast heating"],
            "usage_scene": "night feed",
            "tone": "calm",
            "duration_seconds": 5,
        },
        fact_binding_mode=FactBindingMode.LEGACY_UNBOUND,
    )
    steps = [
        replace(
            s,
            status=VideoStepStatus.COMPLETED if s.key is StepKey.ASSEMBLE_FINAL else s.status,
            output=(
                {
                    "step": "assemble_final",
                    "data": {
                        "storage_path": (
                            f"tenants/{SYNTHETIC_TEST_TENANT_ID}/{project_id}/escape-final.mp4"
                        )
                    },
                }
                if s.key is StepKey.ASSEMBLE_FINAL
                else s.output
            ),
        )
        for s in base.steps
    ]
    project = replace(base, id=project_id, steps=tuple(steps), created_at=now, updated_at=now)
    await repo.add(project)
    db_session.add(
        VideoProjectAssetRecord(
            id=asset_id,
            project_id=project_id,
            kind="source_video",
            storage_path=f"tenants/{SYNTHETIC_TEST_TENANT_ID}/{project_id}/escape-asset.mp4",
            sha256=hashlib.sha256(b"placeholder").hexdigest(),
            mime_type="video/mp4",
            size_bytes=11,
            created_at=now,
        )
    )
    await db_session.flush()

    resp_asset = await client.get(f"/api/v1/video-projects/{project_id}/assets/{asset_id}/file")
    assert resp_asset.status_code == 404
    resp_artifact = await client.get(f"/api/v1/video-projects/{project_id}/artifact")
    assert resp_artifact.status_code == 404

    # Cross-tenant storage_path stored directly in DB is also rejected with 404.
    cross_project_id = uuid4()
    cross_asset_id = uuid4()
    cross_proj = replace(
        base,
        id=cross_project_id,
        steps=tuple(
            replace(
                s,
                status=VideoStepStatus.COMPLETED if s.key is StepKey.ASSEMBLE_FINAL else s.status,
                output=(
                    {
                        "step": "assemble_final",
                        "data": {
                            "storage_path": (
                                f"tenants/{other_tenant}/motion-references/other-secret.mp4"
                            )
                        },
                    }
                    if s.key is StepKey.ASSEMBLE_FINAL
                    else s.output
                ),
            )
            for s in base.steps
        ),
        created_at=now,
        updated_at=now,
    )
    await repo.add(cross_proj)
    db_session.add(
        VideoProjectAssetRecord(
            id=cross_asset_id,
            project_id=cross_project_id,
            kind="source_video",
            storage_path=f"tenants/{other_tenant}/{cross_project_id}/source.mp4",
            sha256=hashlib.sha256(b"placeholder").hexdigest(),
            mime_type="video/mp4",
            size_bytes=11,
            created_at=now,
        )
    )
    await db_session.flush()
    assert (
        await client.get(
            f"/api/v1/video-projects/{cross_project_id}/assets/{cross_asset_id}/file"
        )
    ).status_code == 404
    assert (await client.get(f"/api/v1/video-projects/{cross_project_id}/artifact")).status_code == 404

    # 3. Symlink escape on read-only video-generations artifact download.
    gen_id = uuid4()
    gen_dir = video_root / "tenants" / str(SYNTHETIC_TEST_TENANT_ID) / str(gen_id)
    gen_dir.mkdir(parents=True, exist_ok=True)
    (gen_dir / "escape-gen.mp4").symlink_to(outside_secret)
    db_session.add(
        VideoGenerationRecord(
            id=gen_id,
            tenant_id=SYNTHETIC_TEST_TENANT_ID,
            idempotency_key=f"gen-symlink-{gen_id}",
            input_digest="e" * 64,
            scene_key="product_direct",
            prompt="test",
            model="minimax-video-h3",
            fallback_model="kling-video-v4",
            duration_seconds=5,
            resolution="768P",
            aspect_ratio="9:16",
            audio=False,
            inputs={},
            status="succeeded",
            provider="tokenhub",
            provider_task_id="t-1",
            artifact={
                "storage_path": f"tenants/{SYNTHETIC_TEST_TENANT_ID}/{gen_id}/escape-gen.mp4",
                "sha256": hashlib.sha256(b"x").hexdigest(),
                "mime_type": "video/mp4",
                "size_bytes": 1,
                "duration_seconds": 5.0,
                "width": 720,
                "height": 1280,
                "video_codec": "h264",
                "has_audio": False,
            },
            revision=1,
            created_at=now,
            updated_at=now,
        )
    )
    await db_session.flush()
    resp_gen = await client.get(f"/api/v1/video-generations/{gen_id}/artifact")
    assert resp_gen.status_code == 404
