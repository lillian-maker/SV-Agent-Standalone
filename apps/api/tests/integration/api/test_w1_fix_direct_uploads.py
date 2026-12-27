"""W1-FIX tests for DEF-W1-002 (direct upload TOCTOU), DEF-W1-003 (cleanup), and DEF-W1-006."""

from __future__ import annotations

import asyncio
import hashlib
import shutil
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.api.routes import studio_uploads as studio_uploads_route
from app.application import direct_uploads
from app.domain.identity.web_session import WEB_SESSION_COOKIE_NAME
from app.settings import settings
from tests.integration.api.test_studio_b3_features import (
    _csrf,
    _seed_and_login_tenant,
    _setup_committed_app,
)
from tests.integration.api.test_web_session_auth import HTTPS_ORIGIN

_PNG_A = b"\x89PNG\r\n\x1a\n" + b"A" * 128
_PNG_B = b"\x89PNG\r\n\x1a\n" + b"B" * 192
_VALID_MP4 = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2" + b"\x00" * 64
_FAKE_PNG_SCRIPT = b"#!/bin/sh\necho not-an-image\n"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class _PausedAsyncStream:
    """Async byte stream yielding part 1, signalling mid-stream, waiting, then yielding part 2."""

    def __init__(
        self,
        payload: bytes,
        *,
        entered: asyncio.Event,
        release: asyncio.Event,
    ) -> None:
        self._payload = payload
        self._entered = entered
        self._release = release

    async def __aiter__(self) -> AsyncIterator[bytes]:
        mid = max(1, len(self._payload) // 2)
        yield self._payload[:mid]
        self._entered.set()
        await self._release.wait()
        yield self._payload[mid:]


async def test_concurrent_put_and_complete_complete_wins_returns_409_and_preserves_disk_and_sha256(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """DEF-W1-002 order 1: complete commits verified first; delayed PUT gets 409 and never overwrites."""
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    try:
        tid, _bid, _sub, sid, csrf = await _seed_and_login_tenant(
            app, factory, provider, label="toctou1"
        )
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN
        ) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
            init = await client.post(
                "/api/v1/uploads",
                headers=_csrf(csrf),
                json={
                    "filename": "race1.png",
                    "content_type": "image/png",
                    "size_bytes": len(_PNG_B),
                    "purpose": "product_image",
                },
            )
            assert init.status_code == 201
            info = init.json()
            uid = UUID(info["upload_id"])

            # Initial valid upload (PNG A) -> status='uploaded'.
            put_a = await client.put(
                info["upload_url"],
                headers=info["required_headers"],
                content=_PNG_A,
            )
            assert put_a.status_code == 200

            # Pause PUT #2 (PNG B) after pre-lock check inside the real upload route.
            entered = asyncio.Event()
            release = asyncio.Event()
            orig_stage = direct_uploads.stage_local_upload_stream

            async def _paused_stage(
                record: Any,
                *,
                body_stream: AsyncIterator[bytes],
                declared_content_type: str | None,
                output_root: Path,
            ) -> tuple[Path, Path, int]:
                chunks = [chunk async for chunk in body_stream]
                payload = b"".join(chunks)
                paused_iter = _PausedAsyncStream(
                    payload, entered=entered, release=release
                ).__aiter__()
                return await orig_stage(
                    record,
                    body_stream=paused_iter,
                    declared_content_type=declared_content_type,
                    output_root=output_root,
                )

            monkeypatch.setattr(
                studio_uploads_route, "stage_local_upload_stream", _paused_stage
            )

            put_task = asyncio.create_task(
                client.put(
                    info["upload_url"],
                    headers=info["required_headers"],
                    content=_PNG_B,
                )
            )
            await asyncio.wait_for(entered.wait(), timeout=5.0)

            # While PUT #2 is paused mid-stream, complete finalizes PNG A.
            comp = await client.post(
                f"/api/v1/uploads/{uid}/complete",
                headers=_csrf(csrf),
                json={},
            )
            assert comp.status_code == 200
            comp_body = comp.json()
            assert comp_body["verified"] is True
            assert comp_body["sha256"] == _sha256(_PNG_A)

            # Release PUT #2 -> MUST return 409 UPLOAD_ALREADY_FINALIZED.
            release.set()
            put_b = await asyncio.wait_for(put_task, timeout=5.0)
            assert put_b.status_code == 409
            assert put_b.json()["code"] == "UPLOAD_ALREADY_FINALIZED"

            # Verify DB sha256, disk bytes, GET /file, and zero leftover .tmp-* files.
            async with factory() as s:
                bind_session_tenant_sql = text(
                    "SELECT status, sha256, object_key FROM direct_uploads WHERE id = :id"
                )
                from app.adapters.db.tenant_guard import bind_session_tenant

                bind_session_tenant(s, tid)
                row = (await s.execute(bind_session_tenant_sql, {"id": uid})).one()
                assert row.status == "verified"
                assert row.sha256 == _sha256(_PNG_A)
                disk_path = tmp_path / row.object_key
                assert disk_path.read_bytes() == _PNG_A
                assert list(disk_path.parent.glob(".tmp-*")) == []

            served = await client.get(f"/api/v1/uploads/{uid}/file")
            assert served.status_code == 200
            assert served.content == _PNG_A
            assert _sha256(served.content) == _sha256(_PNG_A)
    finally:
        await engine.dispose()


async def test_concurrent_put_and_complete_put_wins_complete_hashes_new_bytes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """DEF-W1-002 order 2: PUT holds FOR UPDATE first; complete waits and hashes new PNG B bytes."""
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    try:
        tid, _bid, _sub, sid, csrf = await _seed_and_login_tenant(
            app, factory, provider, label="toctou2"
        )
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN
        ) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
            init = await client.post(
                "/api/v1/uploads",
                headers=_csrf(csrf),
                json={
                    "filename": "race2.png",
                    "content_type": "image/png",
                    "size_bytes": len(_PNG_B),
                    "purpose": "product_image",
                },
            )
            assert init.status_code == 201
            info = init.json()
            uid = UUID(info["upload_id"])

            # Initial valid upload (PNG A).
            assert (
                await client.put(
                    info["upload_url"],
                    headers=info["required_headers"],
                    content=_PNG_A,
                )
            ).status_code == 200

            # Hold inside FOR UPDATE on PUT #2 so complete deterministically waits on the PG row lock.
            det_locked = asyncio.Event()
            det_release = asyncio.Event()
            orig_get_for_put = studio_uploads_route.get_upload_for_signature_put
            det_triggered = False

            async def _det_get_for_put(
                session: Any, upload_id: UUID, *, for_update: bool = False
            ) -> Any:
                nonlocal det_triggered
                rec = await orig_get_for_put(session, upload_id, for_update=for_update)
                if for_update and upload_id == uid and not det_triggered:
                    det_triggered = True
                    det_locked.set()
                    await det_release.wait()
                return rec

            monkeypatch.setattr(
                studio_uploads_route,
                "get_upload_for_signature_put",
                _det_get_for_put,
            )

            put_task = asyncio.create_task(
                client.put(
                    info["upload_url"],
                    headers=info["required_headers"],
                    content=_PNG_B,
                )
            )
            await asyncio.wait_for(det_locked.wait(), timeout=5.0)
            # PUT #2 now holds FOR UPDATE on uid. Launch complete, which MUST wait on PG row lock.
            comp_task = asyncio.create_task(
                client.post(
                    f"/api/v1/uploads/{uid}/complete",
                    headers=_csrf(csrf),
                    json={},
                )
            )
            await asyncio.sleep(0.15)
            assert not comp_task.done(), "complete must block on PUT's FOR UPDATE lock"
            det_release.set()

            put_res, comp_res = await asyncio.wait_for(
                asyncio.gather(put_task, comp_task), timeout=5.0
            )
            assert put_res.status_code == 200
            assert comp_res.status_code == 200
            assert comp_res.json()["sha256"] == _sha256(_PNG_B)

            from app.adapters.db.tenant_guard import bind_session_tenant

            async with factory() as s:
                bind_session_tenant(s, tid)
                row = (
                    await s.execute(
                        text(
                            "SELECT status, sha256, object_key FROM direct_uploads WHERE id = :id"
                        ),
                        {"id": uid},
                    )
                ).one()
                assert row.status == "verified"
                assert row.sha256 == _sha256(_PNG_B)
                disk_path = tmp_path / row.object_key
                assert disk_path.read_bytes() == _PNG_B
                assert list(disk_path.parent.glob(".tmp-*")) == []

            served = await client.get(f"/api/v1/uploads/{uid}/file")
            assert served.status_code == 200
            assert served.content == _PNG_B
    finally:
        await engine.dispose()


async def test_rejected_upload_deletes_object_immediately_and_cleanup_purges_expired_without_touching_verified(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """DEF-W1-003: rejected deletes immediately; expired cleanup never deletes verified or active uploads."""
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    try:
        tid, _bid, _sub, sid, csrf = await _seed_and_login_tenant(
            app, factory, provider, label="cleanup"
        )
        from app.adapters.db.tenant_guard import bind_session_tenant

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN
        ) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)

            async def _init(name: str, size: int) -> dict[str, Any]:
                r = await client.post(
                    "/api/v1/uploads",
                    headers=_csrf(csrf),
                    json={
                        "filename": name,
                        "content_type": "image/png",
                        "size_bytes": size,
                        "purpose": "product_image",
                    },
                )
                assert r.status_code == 201
                return dict(r.json())

            # A. Disguised script rejected by MIME sniffing -> deleted immediately.
            fake = await _init("fake.png", len(_FAKE_PNG_SCRIPT))
            assert (
                await client.put(
                    fake["upload_url"],
                    headers=fake["required_headers"],
                    content=_FAKE_PNG_SCRIPT,
                )
            ).status_code == 200
            comp_fake = await client.post(
                f"/api/v1/uploads/{fake['upload_id']}/complete",
                headers=_csrf(csrf),
                json={},
            )
            assert comp_fake.status_code == 422
            assert comp_fake.json()["code"] == "UPLOAD_CONTENT_MISMATCH"

            # B. Valid PNG rejected by expected_sha256 mismatch -> deleted immediately.
            bad_sha = await _init("badsha.png", len(_PNG_A))
            assert (
                await client.put(
                    bad_sha["upload_url"],
                    headers=bad_sha["required_headers"],
                    content=_PNG_A,
                )
            ).status_code == 200
            comp_bad_sha = await client.post(
                f"/api/v1/uploads/{bad_sha['upload_id']}/complete",
                headers=_csrf(csrf),
                json={"expected_sha256": "0" * 64},
            )
            assert comp_bad_sha.status_code == 422

            # Seed 4 records for expired cleanup:
            exp_init = await _init("exp_init.png", len(_PNG_A))
            exp_upl = await _init("exp_upl.png", len(_PNG_A))
            assert (
                await client.put(
                    exp_upl["upload_url"],
                    headers=exp_upl["required_headers"],
                    content=_PNG_A,
                )
            ).status_code == 200
            active_upl = await _init("active_upl.png", len(_PNG_A))
            assert (
                await client.put(
                    active_upl["upload_url"],
                    headers=active_upl["required_headers"],
                    content=_PNG_A,
                )
            ).status_code == 200
            verified_old = await _init("verified_old.png", len(_PNG_A))
            assert (
                await client.put(
                    verified_old["upload_url"],
                    headers=verified_old["required_headers"],
                    content=_PNG_A,
                )
            ).status_code == 200
            assert (
                await client.post(
                    f"/api/v1/uploads/{verified_old['upload_id']}/complete",
                    headers=_csrf(csrf),
                    json={},
                )
            ).status_code == 200

            async with factory() as s:
                bind_session_tenant(s, tid)
                rows = {
                    str(r.id): (r.status, r.object_key)
                    for r in (
                        await s.execute(
                            text(
                                "SELECT id, status, object_key FROM direct_uploads WHERE tenant_id = :tid"
                            ),
                            {"tid": tid},
                        )
                    ).all()
                }

            # Assert rejected files deleted immediately.
            assert rows[fake["upload_id"]][0] == "rejected"
            assert not (tmp_path / rows[fake["upload_id"]][1]).exists()
            assert rows[bad_sha["upload_id"]][0] == "rejected"
            assert not (tmp_path / rows[bad_sha["upload_id"]][1]).exists()

            # Drop a stray file under exp_init to prove cleanup handles initiated leftovers too.
            exp_init_path = tmp_path / rows[exp_init["upload_id"]][1]
            exp_init_path.parent.mkdir(parents=True, exist_ok=True)
            exp_init_path.write_bytes(b"leftover")

            past = datetime.now(UTC) - timedelta(hours=2)
            async with factory() as s, s.begin():
                bind_session_tenant(s, tid)
                await s.execute(
                    text(
                        "UPDATE direct_uploads SET expires_at = :past "
                        "WHERE id IN (:a, :b, :c)"
                    ),
                    {
                        "past": past,
                        "a": UUID(exp_init["upload_id"]),
                        "b": UUID(exp_upl["upload_id"]),
                        "c": UUID(verified_old["upload_id"]),
                    },
                )

            cleanup_res = await direct_uploads.reconcile_expired_direct_uploads(
                factory, output_root=tmp_path
            )
            assert cleanup_res.expired_count >= 2
            assert cleanup_res.deleted_files >= 2

            async with factory() as s:
                bind_session_tenant(s, tid)
                after = {
                    str(r.id): r.status
                    for r in (
                        await s.execute(
                            text(
                                "SELECT id, status FROM direct_uploads WHERE tenant_id = :tid"
                            ),
                            {"tid": tid},
                        )
                    ).all()
                }

            assert after[exp_init["upload_id"]] == "expired"
            assert not exp_init_path.exists()
            assert after[exp_upl["upload_id"]] == "expired"
            assert not (tmp_path / rows[exp_upl["upload_id"]][1]).exists()
            assert after[active_upl["upload_id"]] == "uploaded"
            assert (tmp_path / rows[active_upl["upload_id"]][1]).exists()
            assert after[verified_old["upload_id"]] == "verified"
            assert (tmp_path / rows[verified_old["upload_id"]][1]).exists()

            served = await client.get(f"/api/v1/uploads/{verified_old['upload_id']}/file")
            assert served.status_code == 200
            assert served.content == _PNG_A
    finally:
        await engine.dispose()


def test_production_upload_signing_secret_forbids_ephemeral_fallback_while_dev_allows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """DEF-W1-006(1): production refuses empty upload signing secrets; dev/test keep ephemeral fallback."""
    monkeypatch.setattr(settings, "web_session_secret", None)
    monkeypatch.setattr(settings, "web_session_secret_previous", None)
    monkeypatch.setattr(settings, "resource_ticket_secret", None)

    for non_prod in ("development", "test"):
        monkeypatch.setattr(settings, "environment", non_prod)
        keys = direct_uploads._upload_signing_keys()
        assert len(keys) == 1 and len(keys[0]) == 32
        direct_uploads.validate_direct_upload_signing_secret(settings)

    monkeypatch.setattr(settings, "environment", "production")
    with pytest.raises(RuntimeError, match="upload signing secret"):
        direct_uploads.validate_direct_upload_signing_secret(settings)
    with pytest.raises(RuntimeError, match="upload signing secret"):
        direct_uploads._upload_signing_keys()


async def test_production_video_complete_refuses_when_ffprobe_missing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """DEF-W1-006(2): production refuses to silently skip ffprobe on video complete."""
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    try:
        tid, _bid, _sub, sid, csrf = await _seed_and_login_tenant(
            app, factory, provider, label="ffprobep"
        )
        from app.adapters.db.tenant_guard import bind_session_tenant

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN
        ) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
            init = await client.post(
                "/api/v1/uploads",
                headers=_csrf(csrf),
                json={
                    "filename": "clip.mp4",
                    "content_type": "video/mp4",
                    "size_bytes": len(_VALID_MP4),
                    "purpose": "reference_video",
                },
            )
            assert init.status_code == 201
            info = init.json()
            uid = UUID(info["upload_id"])
            assert (
                await client.put(
                    info["upload_url"],
                    headers=info["required_headers"],
                    content=_VALID_MP4,
                )
            ).status_code == 200

            monkeypatch.setattr(shutil, "which", lambda _cmd: None)
            monkeypatch.setattr(settings, "environment", "production")
            comp_prod = await client.post(
                f"/api/v1/uploads/{uid}/complete",
                headers=_csrf(csrf),
                json={},
            )
            assert comp_prod.status_code == 503
            assert comp_prod.json()["code"] == "DEPENDENCY_UNAVAILABLE"

            async with factory() as s:
                bind_session_tenant(s, tid)
                status_after = await s.scalar(
                    text("SELECT status FROM direct_uploads WHERE id = :id"),
                    {"id": uid},
                )
            assert status_after != "verified"

            # Non-production preserves existing fallback.
            monkeypatch.setattr(settings, "environment", "development")
            comp_dev = await client.post(
                f"/api/v1/uploads/{uid}/complete",
                headers=_csrf(csrf),
                json={},
            )
            assert comp_dev.status_code == 200
            assert comp_dev.json()["verified"] is True
    finally:
        await engine.dispose()


async def test_upload_init_size_bytes_cap_reads_from_settings_above_200mb(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """DEF-W1-006(3): UploadInitInput.size_bytes accepts values above 200MB when settings allow."""
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    monkeypatch.setattr(settings, "studio_upload_video_max_bytes", 350 * 1024 * 1024)
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    try:
        _tid, _bid, _sub, sid, csrf = await _seed_and_login_tenant(
            app, factory, provider, label="cap350"
        )
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN
        ) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
            ok = await client.post(
                "/api/v1/uploads",
                headers=_csrf(csrf),
                json={
                    "filename": "large.mp4",
                    "content_type": "video/mp4",
                    "size_bytes": 300 * 1024 * 1024,
                    "purpose": "reference_video",
                },
            )
            assert ok.status_code == 201
            assert ok.json()["max_size_bytes"] == 350 * 1024 * 1024

            too_big = await client.post(
                "/api/v1/uploads",
                headers=_csrf(csrf),
                json={
                    "filename": "toolarge.mp4",
                    "content_type": "video/mp4",
                    "size_bytes": 360 * 1024 * 1024,
                    "purpose": "reference_video",
                },
            )
            assert too_big.status_code == 413
            assert too_big.json()["code"] == "UPLOAD_TOO_LARGE"
    finally:
        await engine.dispose()
