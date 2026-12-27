from __future__ import annotations

import asyncio
import hashlib
import io
import json
import logging
import os
import zipfile
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    PublicFormat,
)
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.adapters.db.delivery_envelope_models import VideoDeliveryEnvelopeRecord
from app.adapters.db.repositories import ProductRepository
from app.adapters.db.tenant_guard import tenant_scope
from app.adapters.db.video_project_models import VideoProjectRecord
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.sagepack import (
    MANIFEST_FILENAME,
    OfficialKeyRingEntry,
    OfficialPublicKeyRing,
    SagepackVerificationError,
    strict_canonical_json,
    verify_sagepack,
)
from app.api.auth import resource_ticket_cookie_name
from app.application.delivery_envelopes import DeliveryEnvelopeService
from app.application.video_project_reviews import VideoProjectReviewService
from app.domain.identity.web_session import WEB_SESSION_COOKIE_NAME
from app.domain.products.entities import FactStatus, ProductFact, ProductSnapshot, ProductSource, SourceType
from app.domain.video.projects import FactBindingMode, VideoProject, VideoProjectStatus, VideoStepStatus
from app.domain.video.review import ReviewThresholds
from app.domain.video.scenes import SceneKey, StepKey
from app.settings import settings
from tests.contracts.loader import build_validator, load_schema
from tests.helpers.local_oidc import LocalTestWebOidcProvider
from tests.integration.api.conftest import (
    TEST_BILLING_ACCOUNT_ID,
    TEST_EMAIL,
    TEST_IDENTITY_HASH_KEY,
    TEST_SUB,
    TEST_USER_ID,
    seed_bearer_identity,
)
from tests.integration.api.test_web_session_auth import (
    HTTPS_ORIGIN,
    _build_web_app,
    _complete_login,
)
from tests.integration.conftest import SYNTHETIC_TEST_TENANT_ID


class _NoopContactSheet:
    async def create(self, video_path: Path, output_path: Path) -> Path:
        output_path.write_bytes(b"\xff\xd8\xff\xe0dummy-jpeg")
        return output_path


def _ephemeral_ed25519() -> tuple[bytes, str]:
    key = Ed25519PrivateKey.generate()
    priv = key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
    pub = key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode("utf-8")
    return priv, pub


def _key_ring(key_id: str, pub_pem: str) -> OfficialPublicKeyRing:
    return OfficialPublicKeyRing(
        ring_version="1.0.0",
        keys=(
            OfficialKeyRingEntry(
                key_id=key_id,
                signature_alg="ed25519",
                public_key_pem=pub_pem,
                status="active",
                introduced_epoch="1.4",
            ),
        ),
    )


async def _setup_web_and_desktop(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    configure_signing: bool = True,
) -> tuple[Any, async_sessionmaker[AsyncSession], str, str, str, OfficialPublicKeyRing | None]:
    provider = LocalTestWebOidcProvider()
    app, factory = await _build_web_app(db_session, monkeypatch, provider)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    monkeypatch.setattr(settings, "sage_desktop_oidc_issuer", provider.issuer)
    monkeypatch.setattr(settings, "sage_desktop_oidc_jwks_uri", provider.jwks_uri)
    monkeypatch.setattr(settings, "sage_desktop_oidc_audience", provider.audience)
    monkeypatch.setattr(settings, "sage_desktop_oidc_client_id", None)
    app.state.jwks_client = provider.build_jwks_client()

    ring: OfficialPublicKeyRing | None = None
    if configure_signing:
        priv_pem, pub_pem = _ephemeral_ed25519()
        key_file = tmp_path / "b5-test-signing.key"
        key_file.write_bytes(priv_pem)
        monkeypatch.setattr(settings, "sagepack_signing_key_id", "b5-test-key-01")
        monkeypatch.setattr(settings, "sagepack_signing_private_key_file", str(key_file))
        ring = _key_ring("b5-test-key-01", pub_pem)
    else:
        monkeypatch.setattr(settings, "sagepack_signing_key_id", "")
        monkeypatch.setattr(settings, "sagepack_signing_private_key_file", "")

    async with factory() as seed_session:
        await seed_bearer_identity(
            seed_session,
            tenant_id=SYNTHETIC_TEST_TENANT_ID,
            billing_account_id=TEST_BILLING_ACCOUNT_ID,
            user_id=TEST_USER_ID,
            issuer=provider.issuer,
            subject=TEST_SUB,
            email=TEST_EMAIL,
            role="owner",
            hash_key=TEST_IDENTITY_HASH_KEY.encode("utf-8"),
        )
        await seed_session.commit()

    bearer = provider.oidc.sign(sub=TEST_SUB, email=TEST_EMAIL, email_verified=True)
    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        code, state, _nonce = await _complete_login(client, provider, sub=TEST_SUB, email=TEST_EMAIL)
        cb = await client.get(
            "/api/v1/auth/callback", params={"code": code, "state": state}, follow_redirects=False
        )
        assert cb.status_code == 302
        sid = cb.cookies.get(WEB_SESSION_COOKIE_NAME)
        assert sid
        csrf_resp = await client.get("/api/v1/auth/csrf", cookies={WEB_SESSION_COOKIE_NAME: sid})
        assert csrf_resp.status_code == 200
        csrf_token = csrf_resp.json()["csrf_token"]
    return app, factory, sid, csrf_token, bearer, ring


async def _seed_passed_project_with_mp4(
    session: AsyncSession,
    output_root: Path,
    *,
    tenant_id: UUID = SYNTHETIC_TEST_TENANT_ID,
    mp4_bytes: bytes = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom-b5-test-v1",
    context_pointers: dict[str, Any] | None = None,
    provider_name: str = "fake_video",
    verdict_fail: bool = False,
    evidence_kind: str = "user_assertion",
    add_human_review: bool = False,
) -> tuple[UUID, Path, str, UUID | None]:
    now = datetime.now(UTC)
    prod_repo = ProductRepository(session)
    source = ProductSource.create(
        id=uuid4(),
        source_type=SourceType.MANUAL,
        raw_payload={"title": "B5 Test Bottle"},
    )
    await prod_repo.add_source(source)
    snap = ProductSnapshot.create(
        id=uuid4(),
        source_id=source.id,
        title="B5 Test Bottle",
        description="A synthetic bottle",
        category_path=("home",),
        images=(),
        created_at=now,
    )
    await prod_repo.add_snapshot(snap)
    fact = ProductFact.create(
        id=uuid4(),
        snapshot_id=snap.id,
        claim_type="feature",
        claim="Keeps drinks warm for 6 hours",
        value={"hours": 6},
        evidence_kind=evidence_kind,
        evidence_locator="manual",
        evidence_excerpt="Packaging claim",
        confidence="0.95",
        status=FactStatus.LOCKED,
        updated_at=now,
    )
    await prod_repo.add_fact(fact)

    proj = VideoProject.create(
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="B5 Delivery Test Project",
        brief={
            "product_name": "B5 Test Bottle",
            "selling_points": ["Warm"],
            "usage_scene": "日常电商展示",
            "tone": "简洁真诚",
            "duration_seconds": 15,
        },
        now=now,
        product_id=source.id,
        fact_snapshot_id=snap.id,
        fact_binding_mode=FactBindingMode.BOUND,
        selected_fact_ids=(fact.id,),
        created_by_user_id="creator-1",
        target_duration_seconds=15,
        context_pointers=context_pointers or {"tenant_id": str(tenant_id)},
    )
    rel_dir = output_root / "tenants" / str(tenant_id) / str(proj.id)
    rel_dir.mkdir(parents=True, exist_ok=True)
    final_path = rel_dir / "final.mp4"
    final_path.write_bytes(mp4_bytes)
    sub_path = rel_dir / "captions.srt"
    sub_path.write_text("1\n00:00:00,000 --> 00:00:02,000\nWarm drinks\n", encoding="utf-8")
    digest = hashlib.sha256(mp4_bytes).hexdigest()

    # Complete all steps with ASSEMBLE_FINAL pointing at our synthetic MP4.
    updated_steps = []
    for step in proj.steps:
        if step.key is StepKey.ASSEMBLE_FINAL:
            updated_steps.append(
                type(step)(
                    key=step.key,
                    label=step.label,
                    gate_after=step.gate_after,
                    status=VideoStepStatus.FAILED if verdict_fail else VideoStepStatus.COMPLETED,
                    output={
                        "step": StepKey.ASSEMBLE_FINAL.value,
                        "data": {
                            "storage_path": f"tenants/{tenant_id}/{proj.id}/final.mp4",
                            "subtitle_path": f"tenants/{tenant_id}/{proj.id}/captions.srt",
                            "sha256": digest,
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
                    },
                    started_at=now,
                    finished_at=now,
                )
            )
        else:
            updated_steps.append(
                type(step)(
                    key=step.key,
                    label=step.label,
                    gate_after=step.gate_after,
                    status=VideoStepStatus.COMPLETED,
                    output={"step": step.key.value, "provider": provider_name},
                    started_at=now,
                    finished_at=now,
                )
            )
    completed = replace(
        proj,
        status=VideoProjectStatus.FAILED if verdict_fail else VideoProjectStatus.COMPLETED,
        steps=tuple(updated_steps),
        current_step_index=len(updated_steps) - 1,
        updated_at=now,
    )
    repo = VideoProjectRepository(session, tenant_id=tenant_id)
    await repo.add(completed)
    await repo.append_event(
        completed.id,
        "video.project.video_submitted",
        {
            "step": "seedance_clips",
            "operation": "video",
            "provider": provider_name,
            "model": "test-model",
            "status": "succeeded",
            "units": {"seconds": 15},
            "estimated_cost": "0.00",
        },
    )
    if add_human_review:
        await repo.append_event(
            completed.id,
            "video.project.human_reviewed",
            {
                "reviewer": "independent-reviewer-2",
                "decision": "pass",
                "notes": "checked",
                "technical_verdict": "pass",
            },
        )
    return completed.id, final_path, digest, snap.id


async def test_context_pointers_verbatim_validation_and_insert_once_flows(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    app, factory, sid, csrf_token, bearer, _ring = await _setup_web_and_desktop(
        db_session, monkeypatch, tmp_path
    )
    ptrs = {
        "tenant_id": str(SYNTHETIC_TEST_TENANT_ID),
        "scope_id": "scope-b5-01",
        "matter_id": "matter-b5-01",
        "case_id": "case-b5-01",
        "metric_version": "metrics-v1.0",
    }

    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        # 1. Studio create with 5 valid pointers -> verbatim saved.
        r_ok = await client.post(
            "/api/v1/studio/video-projects",
            cookies={WEB_SESSION_COOKIE_NAME: sid},
            headers={
                "Origin": HTTPS_ORIGIN,
                "X-CSRF-Token": csrf_token,
                "Idempotency-Key": f"b5-ctx-{uuid4()}",
            },
            json={
                "title": "Context Pointer Studio Project",
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
                "context_pointers": ptrs,
            },
        )
        assert r_ok.status_code == 201, r_ok.text
        body = r_ok.json()
        assert body["context_pointers"] == ptrs

        # 1b. Studio storyboard-based create with 5 valid pointers -> verbatim saved once.
        from tests.integration.video.test_multishot_pipeline_integration import _seed_storyboard

        async with factory() as sb_session:
            sb_id, _src, _snap, _fact, _prop = await _seed_storyboard(
                sb_session, SYNTHETIC_TEST_TENANT_ID, shot_count=3, shot_duration=5
            )
            await sb_session.commit()
        r_sb = await client.post(
            "/api/v1/studio/video-projects",
            cookies={WEB_SESSION_COOKIE_NAME: sid},
            headers={
                "Origin": HTTPS_ORIGIN,
                "X-CSRF-Token": csrf_token,
                "Idempotency-Key": f"b5-ctx-sb-{uuid4()}",
            },
            json={
                "title": "Context Pointer Storyboard Project",
                "storyboard_id": str(sb_id),
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
                "context_pointers": ptrs,
            },
        )
        assert r_sb.status_code == 201, r_sb.text
        assert r_sb.json()["context_pointers"] == ptrs

        # 2. Tenant mismatch rejected.
        bad_tenant = {**ptrs, "tenant_id": str(uuid4())}
        r_mismatch = await client.post(
            "/api/v1/studio/video-projects",
            cookies={WEB_SESSION_COOKIE_NAME: sid},
            headers={
                "Origin": HTTPS_ORIGIN,
                "X-CSRF-Token": csrf_token,
                "Idempotency-Key": f"b5-ctx-badt-{uuid4()}",
            },
            json={
                "title": "Bad Tenant Project",
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
                "context_pointers": bad_tenant,
            },
        )
        assert r_mismatch.status_code == 422
        assert r_mismatch.json()["code"] == "ACCOUNT_MISMATCH"

        # 3. Invalid format rejected.
        r_badfmt = await client.post(
            "/api/v1/studio/video-projects",
            cookies={WEB_SESSION_COOKIE_NAME: sid},
            headers={
                "Origin": HTTPS_ORIGIN,
                "X-CSRF-Token": csrf_token,
                "Idempotency-Key": f"b5-ctx-badf-{uuid4()}",
            },
            json={
                "title": "Bad Format Project",
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
                "context_pointers": {**ptrs, "case_id": "../evil"},
            },
        )
        assert r_badfmt.status_code == 422
        assert r_badfmt.json()["code"] == "CONTEXT_POINTER_INVALID"

        # 4. Desktop create endpoint also accepts and returns context_pointers verbatim.
        r_desktop = await client.post(
            "/api/desktop/v1/video-projects",
            headers={
                "Authorization": f"Bearer {bearer}",
                "X-Billing-Account": str(TEST_BILLING_ACCOUNT_ID),
            },
            json={
                "scene_key": "fast_mode",
                "title": "Desktop Context Project",
                "brief": {"prompt": "hello"},
                "context_pointers": ptrs,
            },
        )
        assert r_desktop.status_code == 201, r_desktop.text
        assert r_desktop.json()["context_pointers"] == ptrs

        # 5. Embed claim preserves context_pointers across mint -> resolve.
        from app.api.routes import embed as embed_route
        from app.application.embed_claims import InMemoryEmbedClaimStore

        mem_store = InMemoryEmbedClaimStore()
        app.dependency_overrides[embed_route.get_embed_claim_store] = lambda: mem_store
        desktop_proj_id = r_desktop.json()["id"]
        r_mint = await client.post(
            "/api/desktop/v1/embed/claims",
            headers={
                "Authorization": f"Bearer {bearer}",
                "X-Billing-Account": str(TEST_BILLING_ACCOUNT_ID),
            },
            json={
                "subworkbench": "review",
                "project_id": desktop_proj_id,
                "context_pointers": ptrs,
            },
        )
        assert r_mint.status_code == 201, r_mint.text
        matter_ref = r_mint.json()["matter_ref"]
        r_res = await client.post(
            f"/api/desktop/v1/embed/claims/{matter_ref}/resolve",
            headers={
                "Authorization": f"Bearer {bearer}",
                "X-Billing-Account": str(TEST_BILLING_ACCOUNT_ID),
            },
            json={"subworkbench": "review"},
        )
        assert r_res.status_code == 200, r_res.text
        assert r_res.json()["context_pointers"] == ptrs


async def test_envelope_lifecycle_reassembly_tamper_detection_and_sagepack(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    app, factory, sid, csrf_token, bearer, key_ring = await _setup_web_and_desktop(
        db_session, monkeypatch, tmp_path
    )
    assert key_ring is not None
    ptrs = {
        "tenant_id": str(SYNTHETIC_TEST_TENANT_ID),
        "scope_id": "scope-env-01",
        "matter_id": "matter-env-01",
        "case_id": "case-env-01",
        "metric_version": "metrics-v1.0",
    }
    other_tenant_id = UUID("99999999-9999-4999-8999-999999999999")

    async with factory() as s:
        failed_pid, _fp, _fd, _fs = await _seed_passed_project_with_mp4(
            s, tmp_path, verdict_fail=True, context_pointers=ptrs
        )
        passed_pid, final_path, digest_v1, snap_id = await _seed_passed_project_with_mp4(
            s,
            tmp_path,
            context_pointers=ptrs,
            provider_name="fake_video",
            evidence_kind="user_assertion",
            add_human_review=False,
        )
        await s.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        # 1. Review verdict == fail -> 404 DELIVERY_ENVELOPE_NOT_READY, zero rows created.
        r_fail = await client.get(
            f"/api/v1/video-projects/{failed_pid}/delivery-envelope",
            cookies={WEB_SESSION_COOKIE_NAME: sid},
        )
        assert r_fail.status_code == 404
        assert r_fail.json()["code"] == "DELIVERY_ENVELOPE_NOT_READY"

        # 2. Passed review -> mints v1 envelope, matches digest & known_unknowns factually.
        r_env = await client.get(
            f"/api/v1/video-projects/{passed_pid}/delivery-envelope",
            cookies={WEB_SESSION_COOKIE_NAME: sid},
        )
        assert r_env.status_code == 200, r_env.text
        env_v1 = r_env.json()
        assert env_v1["source_project_id"] == str(passed_pid)
        assert env_v1["case_id"] == "case-env-01"
        assert env_v1["stage_id"] == "STG-05"
        assert env_v1["schema_ver"] == "video-delivery-envelope.v1"
        assert env_v1["version"] == 1
        assert env_v1["supersedes_artifact_id"] is None
        assert env_v1["content_hash"] == digest_v1
        assert env_v1["acceptance_status"] == "pending_review"
        assert env_v1["context_pointers"] == ptrs
        assert f"snapshot:{snap_id}" in env_v1["evidence_refs"]
        assert any("假供应商" in u for u in env_v1["known_unknowns"])
        assert any("人工复核" in u for u in env_v1["known_unknowns"])
        assert any("用户声明" in u for u in env_v1["known_unknowns"])

        # Studio detail reports delivery_envelope_ready == True.
        r_det = await client.get(
            f"/api/v1/studio/video-projects/{passed_pid}",
            cookies={WEB_SESSION_COOKIE_NAME: sid},
        )
        assert r_det.status_code == 200
        assert r_det.json()["delivery_envelope_ready"] is True

        # 3. Delivery bundle via web session Cookie, v3 resource ticket, and desktop Bearer.
        r_bundle_web = await client.get(
            f"/api/v1/video-projects/{passed_pid}/delivery-bundle",
            cookies={WEB_SESSION_COOKIE_NAME: sid},
        )
        assert r_bundle_web.status_code == 200, r_bundle_web.text
        assert r_bundle_web.headers["content-type"] == "application/vnd.sage.sagepack+zip"

        bundle_path = f"/api/v1/video-projects/{passed_pid}/delivery-bundle"
        r_ticket = await client.post(
            "/api/v1/auth/resource-tickets",
            cookies={WEB_SESSION_COOKIE_NAME: sid},
            headers={"Origin": HTTPS_ORIGIN, "X-CSRF-Token": csrf_token},
            json={"resource_path": bundle_path},
        )
        assert r_ticket.status_code == 200, r_ticket.text
        t_cookie = resource_ticket_cookie_name(bundle_path)
        t_val = r_ticket.cookies.get(t_cookie)
        assert t_val
        r_bundle_ticket = await client.get(
            bundle_path,
            cookies={t_cookie: t_val},
        )
        assert r_bundle_ticket.status_code == 200

        r_bundle_desktop = await client.get(
            f"/api/desktop/v1/video-projects/{passed_pid}/delivery-bundle",
            headers={
                "Authorization": f"Bearer {bearer}",
                "X-Billing-Account": str(TEST_BILLING_ACCOUNT_ID),
            },
        )
        assert r_bundle_desktop.status_code == 200

        # Verify .sagepack signature, schema, tampering detection & sensitive-leak scan (Q3 #6).
        bundle_bytes = r_bundle_web.content
        verified = verify_sagepack(bundle_bytes, key_ring=key_ring)
        assert verified.verified is True

        bundle_schema = load_schema("docs/contracts/schemas/sage-artifact-bundle-v1.schema.json")
        manifest_validator = build_validator(
            {
                "$schema": bundle_schema["$schema"],
                "$defs": bundle_schema["$defs"],
                "$ref": "#/$defs/SagepackManifest",
            }
        )
        with zipfile.ZipFile(io.BytesIO(bundle_bytes), "r") as zf:
            names = set(zf.namelist())
            assert {"manifest.json", "final.mp4", "envelope.json", "evidence-manifest.json"}.issubset(
                names
            )
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            assert list(manifest_validator.iter_errors(manifest)) == []
            for entry_name in sorted(names):
                if entry_name == "final.mp4":
                    continue
                content = zf.read(entry_name).decode("utf-8")
                assert str(tmp_path) not in content
                assert "/Users/" not in content
                assert "/workspace/" not in content
                assert f"tenants/{SYNTHETIC_TEST_TENANT_ID}" not in content
                assert "BEGIN PRIVATE KEY" not in content
                assert str(other_tenant_id) not in content

            # Tamper envelope.json inside bundle -> verify fails.
            entries = {n: zf.read(n) for n in zf.namelist()}
            entries["envelope.json"] = entries["envelope.json"] + b" "
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zout:
                for n, data in entries.items():
                    zout.writestr(n, data)
            with pytest.raises(SagepackVerificationError):
                verify_sagepack(buf.getvalue(), key_ring=key_ring)

        # 4. Re-assembly produces v2 superseding v1, leaving v1 untouched in DB.
        mp4_v2 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom-b5-test-v2-reassembled"
        digest_v2 = hashlib.sha256(mp4_v2).hexdigest()
        final_path.write_bytes(mp4_v2)
        async with factory() as s:
            rec = await s.get(VideoProjectRecord, passed_pid)
            assert rec is not None
            new_steps = []
            for st in rec.steps:
                if st["key"] == StepKey.ASSEMBLE_FINAL.value:
                    updated = json.loads(json.dumps(st))
                    updated["output"]["data"]["sha256"] = digest_v2
                    new_steps.append(updated)
                else:
                    new_steps.append(st)
            rec.steps = new_steps
            await s.commit()

        r_env_v2 = await client.get(
            f"/api/v1/video-projects/{passed_pid}/delivery-envelope",
            cookies={WEB_SESSION_COOKIE_NAME: sid},
        )
        assert r_env_v2.status_code == 200
        env_v2 = r_env_v2.json()
        assert env_v2["version"] == 2
        assert env_v2["supersedes_artifact_id"] == env_v1["artifact_id"]
        assert env_v2["content_hash"] == digest_v2

        # 5. Tamper final.mp4 on disk -> BOTH envelope and bundle return 409 + log + no path leak!
        final_path.write_bytes(b"TAMPERED-BYTES-ON-DISK")
        caplog.clear()
        with caplog.at_level(logging.WARNING):
            r_tamper_env = await client.get(
                f"/api/v1/video-projects/{passed_pid}/delivery-envelope",
                cookies={WEB_SESSION_COOKIE_NAME: sid},
            )
            r_tamper_bun = await client.get(
                f"/api/v1/video-projects/{passed_pid}/delivery-bundle",
                cookies={WEB_SESSION_COOKIE_NAME: sid},
            )
        for r_t in (r_tamper_env, r_tamper_bun):
            assert r_t.status_code == 409
            assert r_t.json()["code"] == "DELIVERY_CONTENT_HASH_MISMATCH"
            assert str(tmp_path) not in r_t.text
            assert f"tenants/{SYNTHETIC_TEST_TENANT_ID}" not in r_t.text
        assert any("DELIVERY_CONTENT_HASH_MISMATCH" in rec.getMessage() or getattr(rec, "event", "") == "delivery_content_hash_mismatch" for rec in caplog.records)

        # 6. Delete final.mp4 -> fail-closed 409 DELIVERY_CONTENT_HASH_MISMATCH.
        final_path.unlink()
        r_missing = await client.get(
            f"/api/v1/video-projects/{passed_pid}/delivery-envelope",
            cookies={WEB_SESSION_COOKIE_NAME: sid},
        )
        assert r_missing.status_code == 409
        assert r_missing.json()["code"] == "DELIVERY_CONTENT_HASH_MISMATCH"


async def test_envelope_known_unknowns_empty_when_all_factual_conditions_false(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    app, factory, sid, _csrf, _bearer, _ring = await _setup_web_and_desktop(
        db_session, monkeypatch, tmp_path
    )
    async with factory() as s:
        pid, _fp, _dg, _snap = await _seed_passed_project_with_mp4(
            s,
            tmp_path,
            provider_name="external_video_provider",
            evidence_kind="source_field",
            add_human_review=True,
        )
        await s.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        resp = await client.get(
            f"/api/v1/video-projects/{pid}/delivery-envelope",
            cookies={WEB_SESSION_COOKIE_NAME: sid},
        )
    assert resp.status_code == 200, resp.text
    env = resp.json()
    assert env["known_unknowns"] == []
    assert env["acceptance_status"] == "accepted"


async def test_concurrent_envelope_mint_produces_exactly_one_row(tmp_path: Path) -> None:
    conc_url = os.environ.get("SV_CONCURRENCY_TEST_DATABASE_URL")
    assert conc_url, "SV_CONCURRENCY_TEST_DATABASE_URL must be set"
    engine = create_async_engine(conc_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as s:
            with tenant_scope(SYNTHETIC_TEST_TENANT_ID):
                pid, _fp, _dg, _snap = await _seed_passed_project_with_mp4(s, tmp_path)
                await s.commit()

        async def _mint_once() -> str:
            async with factory() as s, s.begin():
                with tenant_scope(SYNTHETIC_TEST_TENANT_ID):
                    rev = VideoProjectReviewService(
                        s,
                        output_root=tmp_path,
                        thresholds=ReviewThresholds(),
                        contact_sheet=_NoopContactSheet(),
                    )
                    svc = DeliveryEnvelopeService(s, output_root=tmp_path, review_service=rev)
                    env = await svc.mint_if_review_passed(pid)
                    assert env is not None
                    return env.artifact_id

        id_a, id_b = await asyncio.gather(_mint_once(), _mint_once())
        assert id_a == id_b

        async with factory() as s:
            with tenant_scope(SYNTHETIC_TEST_TENANT_ID):
                count = await s.scalar(
                    select(func.count())
                    .select_from(VideoDeliveryEnvelopeRecord)
                    .where(VideoDeliveryEnvelopeRecord.project_id == pid)
                )
                assert count == 1
    finally:
        await engine.dispose()
