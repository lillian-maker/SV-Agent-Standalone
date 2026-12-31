"""F-ACC-013 TDD tests: project waiver/freeze state onto studio media-asset downloadable/reusable."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.media_asset_models import AssetRenditionRecord, MediaAssetRecord
from app.adapters.db.points_ledger_models import CreditWaiverEntryRecord
from app.adapters.db.tenant_guard import bind_session_tenant
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.domain.video.projects import FactBindingMode, VideoProject
from app.domain.video.scenes import SceneKey
from app.settings import settings
from tests.helpers.local_oidc import LocalTestWebOidcProvider
from tests.integration.api.conftest import TEST_IDENTITY_HASH_KEY, seed_bearer_identity
from tests.integration.api.test_web_session_auth import (
    HTTPS_ORIGIN,
    _build_web_app,
    _complete_login,
)


async def test_waived_lineage_and_frozen_assets_project_downloadable_reusable_false(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    provider = LocalTestWebOidcProvider()
    app, factory = await _build_web_app(db_session, monkeypatch, provider)

    tid = uuid4()
    billing_id = uuid4()
    sub = f"ffixb013-{uuid4().hex[:6]}"
    email = f"{sub}@example.com"
    now = datetime.now(UTC)

    await seed_bearer_identity(
        db_session,
        tenant_id=tid,
        billing_account_id=billing_id,
        user_id=f"u-{sub}",
        issuer=provider.issuer,
        subject=sub,
        email=email,
        role="owner",
        hash_key=TEST_IDENTITY_HASH_KEY.encode("utf-8"),
    )
    bind_session_tenant(db_session, tid)

    # Create 2 projects: waived and frozen, plus 1 normal project.
    p_waived = VideoProject.create(
        scene=SceneKey.FAST_MODE, title="Waived", brief={"prompt": "w"},
        fact_binding_mode=FactBindingMode.EXEMPT, target_duration_seconds=15, now=now,
    )
    p_frozen = VideoProject.create(
        scene=SceneKey.FAST_MODE, title="Frozen", brief={"prompt": "f"},
        fact_binding_mode=FactBindingMode.EXEMPT, target_duration_seconds=15, now=now,
    )
    p_ok = VideoProject.create(
        scene=SceneKey.FAST_MODE, title="Normal", brief={"prompt": "ok"},
        fact_binding_mode=FactBindingMode.EXEMPT, target_duration_seconds=15, now=now,
    )
    p_lineage = VideoProject.create(
        scene=SceneKey.FAST_MODE, title="Lineage", brief={"prompt": "lin"},
        fact_binding_mode=FactBindingMode.EXEMPT, target_duration_seconds=15, now=now,
    )
    p_repo = VideoProjectRepository(db_session, tenant_id=tid)
    for p in (p_waived, p_frozen, p_ok, p_lineage):
        await p_repo.add(p)

    def _sha(tag: str) -> str:
        return hashlib.sha256(tag.encode()).hexdigest()

    sha_w, sha_f, sha_ok = _sha("waived-bytes"), _sha("frozen-bytes"), _sha("ok-bytes")
    sha_lineage = _sha("lineage-reused-bytes")

    for pid, st, rc, sha in (
        (p_waived.id, "waived", "WAIVER_TECH_REVIEW_FAILED", sha_w),
        (p_frozen.id, "frozen_daily_cap", "WAIVER_DAILY_LIMIT_EXCEEDED", sha_f),
    ):
        db_session.add(
            CreditWaiverEntryRecord(
                id=uuid4(),
                tenant_id=tid,
                billing_account_id=billing_id,
                original_reservation_id=uuid4(),
                project_id=pid,
                credits=125,
                price_card_version="sell-provisional-v1",
                waiver_status=st,
                waiver_reason_code=rc,
                entry_metadata={"assembled_sha256": sha},
                created_at=now,
            )
        )

    def _make_asset(
        pid: UUID, title: str, sha: str, *, source_asset_id: UUID | None = None
    ) -> MediaAssetRecord:
        aid = uuid4()
        rec = MediaAssetRecord(
            id=aid,
            tenant_id=tid,
            asset_kind="final_video",
            source_project_id=pid,
            scene_key="fast_mode",
            step_key="assemble_final",
            step_revision=1,
            artifact_index=0,
            title=title,
            object_key=f"tenants/{tid}/{pid}/{aid}.mp4",
            sha256=sha,
            size_bytes=1024,
            mime_type="video/mp4",
            storage_status="available",
            review_verdict="passed",
            rights_status="authorized",
            source_asset_id=source_asset_id,
            tags=[],
            created_at=now,
            updated_at=now,
        )
        db_session.add(rec)
        return rec

    a_waived = _make_asset(p_waived.id, "Waived Video", sha_w)
    await db_session.flush()
    a_lineage = _make_asset(p_lineage.id, "Reused From Waived", sha_lineage, source_asset_id=a_waived.id)
    a_frozen = _make_asset(p_frozen.id, "Frozen Video", sha_f)
    a_ok = _make_asset(p_ok.id, "Normal Video", sha_ok)
    await db_session.flush()
    for rec in (a_waived, a_lineage, a_frozen, a_ok):
        db_session.add(
            AssetRenditionRecord(
                id=uuid4(),
                asset_id=rec.id,
                rendition_role="original",
                object_key=rec.object_key,
                sha256=rec.sha256,
                size_bytes=1024,
                mime_type="video/mp4",
                is_primary=True,
                storage_status="available",
                created_at=now,
            )
        )
    await db_session.flush()

    del factory
    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:  # type: ignore[arg-type]
        code, state, _nonce = await _complete_login(client, provider, sub=sub, email=email)
        cb = await client.get(
            "/api/v1/auth/callback", params={"code": code, "state": state}, follow_redirects=False
        )
        assert cb.status_code == 302

        for blocked_id, label in (
            (a_waived.id, "waived"),
            (a_lineage.id, "lineage"),
            (a_frozen.id, "frozen"),
        ):
            r = await client.get(f"/api/v1/studio/media-assets/{blocked_id}")
            assert r.status_code == 200
            assert r.json()["downloadable"] is False, f"{label} asset should be downloadable=False"
            assert r.json()["reusable"] is False, f"{label} asset should be reusable=False"

        r_ok = await client.get(f"/api/v1/studio/media-assets/{a_ok.id}")
        assert r_ok.status_code == 200
        assert r_ok.json()["downloadable"] is True
        assert r_ok.json()["reusable"] is True

        r_list = await client.get("/api/v1/studio/media-assets")
        assert r_list.status_code == 200
        by_id = {item["id"]: item for item in r_list.json()["items"]}
        assert by_id[str(a_waived.id)]["downloadable"] is False
        assert by_id[str(a_waived.id)]["reusable"] is False
        assert by_id[str(a_lineage.id)]["downloadable"] is False
        assert by_id[str(a_lineage.id)]["reusable"] is False
        assert by_id[str(a_frozen.id)]["downloadable"] is False
        assert by_id[str(a_frozen.id)]["reusable"] is False
        assert by_id[str(a_ok.id)]["downloadable"] is True
        assert by_id[str(a_ok.id)]["reusable"] is True
