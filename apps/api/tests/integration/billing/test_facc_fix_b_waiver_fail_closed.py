"""F-ACC-008 TDD tests: fail-closed waiver/freeze enforcement when output/asset sha256 is missing."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.tenant_guard import bind_session_tenant, tenant_scope
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.application.points_ledger import (
    ArtifactWaivedNotDeliverableError,
    PointsLedgerService,
)
from app.domain.video.projects import FactBindingMode, VideoProject
from app.domain.video.scenes import SceneKey, StepKey
from app.settings import settings
from tests.integration.billing.test_w2_fix_waiver_egress import (
    _sample_mp4,
    _seed_desktop_and_mcp_auth,
)


async def _seed_waived_project_missing_sha(
    db_session: AsyncSession,
    tmp_path: Path,
    *,
    tid: UUID,
    waiver_status: str,
    reason_code: str,
    tag: str,
    write_file: bool = True,
) -> tuple[UUID, Path, str]:
    now = datetime.now(UTC)
    data = _sample_mp4(tag)
    sha = hashlib.sha256(data).hexdigest()

    proj = VideoProject.create(
        scene=SceneKey.FAST_MODE,
        title=f"Missing SHA {tag}",
        brief={"prompt": "test", "aspect_ratio": "9:16", "duration_seconds": 15},
        fact_binding_mode=FactBindingMode.EXEMPT,
        target_duration_seconds=15,
        now=now,
    )
    rel = f"tenants/{tid}/{proj.id}/final.mp4"
    full = tmp_path / rel
    if write_file:
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_bytes(data)

    # Mark ASSEMBLE_FINAL completed with storage_path ONLY (no sha256!).
    steps = []
    for s in proj.steps:
        if s.key is StepKey.ASSEMBLE_FINAL:
            steps.append(
                {
                    "key": s.key.value,
                    "label": s.label,
                    "gate_after": s.gate_after.value if s.gate_after else None,
                    "status": "completed",
                    "output": {
                        "step": "assemble_final",
                        "data": {"storage_path": rel},  # intentionally NO sha256
                    },
                    "error_code": None,
                    "error_message": None,
                    "started_at": now.isoformat(),
                    "finished_at": now.isoformat(),
                }
            )
        else:
            steps.append(
                {
                    "key": s.key.value,
                    "label": s.label,
                    "gate_after": s.gate_after.value if s.gate_after else None,
                    "status": "completed",
                    "output": None,
                    "error_code": None,
                    "error_message": None,
                    "started_at": now.isoformat(),
                    "finished_at": now.isoformat(),
                }
            )
    await VideoProjectRepository(db_session, tenant_id=tid).add(proj)
    await db_session.execute(
        text(
            "UPDATE video_projects SET status = 'completed', steps = CAST(:steps AS jsonb) "
            "WHERE id = :pid"
        ),
        {"steps": __import__("json").dumps(steps), "pid": proj.id},
    )
    # Seed a waiver/freeze entry tied to assembled_sha256.
    from app.adapters.db.points_ledger_models import CreditWaiverEntryRecord

    db_session.add(
        CreditWaiverEntryRecord(
            id=uuid4(),
            tenant_id=tid,
            billing_account_id=uuid4(),
            original_reservation_id=uuid4(),
            project_id=proj.id,
            credits=125,
            price_card_version="sell-provisional-v1",
            waiver_status=waiver_status,
            waiver_reason_code=reason_code,
            entry_metadata={"assembled_sha256": sha},
            created_at=now,
        )
    )
    await db_session.flush()
    return proj.id, full, sha


@pytest.mark.parametrize(
    ("waiver_status", "reason_code", "tag"),
    [
        ("waived", "WAIVER_TECH_REVIEW_FAILED", "waived-no-sha"),
        ("frozen_daily_cap", "WAIVER_DAILY_LIMIT_EXCEEDED", "frozen-no-sha"),
    ],
)
async def test_artifact_endpoint_fails_closed_when_output_sha256_missing(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    waiver_status: str,
    reason_code: str,
    tag: str,
) -> None:
    from app.adapters.db.session import get_db_session
    from app.main import create_app

    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    tid = uuid4()
    await db_session.execute(
        text("INSERT INTO tenants (id, kind, name, status) VALUES (:id, 'organization', :n, 'active')"),
        {"id": tid, "n": f"FFIXB-008-{tag}"},
    )
    bind_session_tenant(db_session, tid)
    app = create_app()

    async def override_session():
        yield db_session

    app.dependency_overrides[get_db_session] = override_session
    desktop_headers, _mcp_key = await _seed_desktop_and_mcp_auth(
        db_session, monkeypatch, app, tid, tag=tag
    )
    pid, _full, _sha = await _seed_waived_project_missing_sha(
        db_session,
        tmp_path,
        tid=tid,
        waiver_status=waiver_status,
        reason_code=reason_code,
        tag=tag,
    )

    with tenant_scope(tid):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r_art = await client.get(
                f"/api/desktop/v1/video-projects/{pid}/artifact", headers=desktop_headers
            )
            assert r_art.status_code == 409, f"FAIL-OPEN! got {r_art.status_code}: {r_art.text}"
            art_body = r_art.json()
            assert (art_body.get("code") or art_body.get("error", {}).get("reason_code")) == "ARTIFACT_WAIVED_NOT_DELIVERABLE"

            r_bundle = await client.get(
                f"/api/desktop/v1/video-projects/{pid}/review/bundle", headers=desktop_headers
            )
            assert r_bundle.status_code == 409
            bundle_body = r_bundle.json()
            assert (bundle_body.get("code") or bundle_body.get("error", {}).get("reason_code")) == "ARTIFACT_WAIVED_NOT_DELIVERABLE"

            r_env = await client.get(
                f"/api/desktop/v1/video-projects/{pid}/delivery-envelope", headers=desktop_headers
            )
            assert r_env.status_code == 409
            env_body = r_env.json()
            assert (env_body.get("code") or env_body.get("error", {}).get("reason_code")) == "ARTIFACT_WAIVED_NOT_DELIVERABLE"


async def test_waived_project_missing_sha_and_unreadable_file_fails_closed(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    tid = uuid4()
    await db_session.execute(
        text("INSERT INTO tenants (id, kind, name, status) VALUES (:id, 'organization', :n, 'active')"),
        {"id": tid, "n": "FFIXB-008-missing-file"},
    )
    bind_session_tenant(db_session, tid)
    pid, _full, _sha = await _seed_waived_project_missing_sha(
        db_session,
        tmp_path,
        tid=tid,
        waiver_status="waived",
        reason_code="WAIVER_TECH_REVIEW_FAILED",
        tag="missing-file",
        write_file=False,
    )
    with tenant_scope(tid), pytest.raises(ArtifactWaivedNotDeliverableError):
        await PointsLedgerService(db_session, tenant_id=tid).assert_project_artifact_deliverable(
            pid
        )


async def test_media_asset_and_upload_missing_sha_fail_closed(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    tid = uuid4()
    await db_session.execute(
        text("INSERT INTO tenants (id, kind, name, status) VALUES (:id, 'organization', :n, 'active')"),
        {"id": tid, "n": "FFIXB-008-asset-upload"},
    )
    bind_session_tenant(db_session, tid)
    pid, full, _sha = await _seed_waived_project_missing_sha(
        db_session,
        tmp_path,
        tid=tid,
        waiver_status="waived",
        reason_code="WAIVER_TECH_REVIEW_FAILED",
        tag="asset-no-sha",
    )
    with tenant_scope(tid), pytest.raises(ArtifactWaivedNotDeliverableError):
        await PointsLedgerService(db_session, tenant_id=tid).assert_media_asset_deliverable(
            pid,
            asset_sha256=None,
            file_path=full,  # type: ignore[call-arg]
        )

    # Non-existent file when tenant has active waivers must fail closed too.
    with tenant_scope(tid), pytest.raises(ArtifactWaivedNotDeliverableError):
        await PointsLedgerService(
            db_session, tenant_id=tid
        ).assert_file_not_tenant_waiver_blocked(tmp_path / "does-not-exist.mp4")
