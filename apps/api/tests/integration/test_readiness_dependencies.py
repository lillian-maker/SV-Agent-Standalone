"""Integration tests for M3-5 comprehensive /health/ready dependency probes."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.session import get_db_session
from app.api import health
from app.main import create_app


def _make_app_with_session(session: AsyncSession) -> object:
    app = create_app()

    async def override_session() -> AsyncIterator[AsyncSession]:
        yield session

    app.dependency_overrides[get_db_session] = override_session
    return app


@pytest.mark.parametrize(
    "failing_dependency",
    [
        "postgres",
        "alembic_head",
        "redis",
        "celery_worker",
        "encryption_key",
        "disk_writable",
        "object_store",
        "subtitle_fonts",
        "direct_upload_signing_secret",
        "ffprobe",
    ],
)
async def test_readiness_fails_503_without_leaking_internals_when_dependency_down(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    failing_dependency: str,
) -> None:
    secret_marker = "super-secret-internal-host-10.99.88.77"
    monkeypatch.setattr(health.settings, "health_ready_cache_ttl_seconds", 0.0)
    monkeypatch.setattr(health.settings, "health_ready_require_worker", True)
    monkeypatch.setattr(
        health.settings,
        "credential_encryption_key",
        SecretStr(Fernet.generate_key().decode("ascii")),
    )
    monkeypatch.setattr(health.settings, "video_project_output_dir", str(tmp_path))

    async def ok_check() -> str:
        return "ok"

    async def fail_check() -> str:
        raise RuntimeError(f"boom {secret_marker}")

    probes = {
        "postgres": ok_check,
        "alembic_head": ok_check,
        "redis": ok_check,
        "celery_worker": ok_check,
        "encryption_key": ok_check,
        "disk_writable": ok_check,
        "object_store": ok_check,
        "subtitle_fonts": ok_check,
        "direct_upload_signing_secret": ok_check,
        "ffprobe": ok_check,
    }
    probes[failing_dependency] = fail_check
    monkeypatch.setattr(health, "build_readiness_probes", lambda _session: probes)

    app = _make_app_with_session(db_session)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:  # type: ignore[arg-type]
        resp = await client.get("/health/ready")
        assert resp.status_code == 503
        assert secret_marker not in resp.text
        assert resp.json().get("request_id")

        # Recover dependency and confirm return to 200
        probes[failing_dependency] = ok_check
        recovered = await client.get("/health/ready")
        assert recovered.status_code == 200
        body = recovered.json()
        assert body["status"] == "ok"
        assert body["checks"][failing_dependency] == "ok"


@pytest.mark.parametrize(
    ("db_revision", "expected_ready"),
    [
        ("0040_batch_aspect_quotas", False),          # behind head 0042
        ("0041_avatar_licensing_dubbing", False),     # behind head 0042
        ("0042_project_cancelled_status", True),      # equal to code head
        ("0043_future_forward_expand", True),         # newer than code head (rollback-safe)
        ("0039_viral_replication_runtime", False),    # B7 revision behind head
        ("0038_mcp_real_runs_auth_audit", False),     # B6 revision behind head
        ("0037_credits_sell_card_managed", False),    # B4 revision behind head
        ("0036_delivery_envelopes_ctx", False),       # B5 revision behind head
        ("0035_studio_uploads_limits_cap", False),    # B3 revision behind head
        ("0034_shots_and_multiclip", False),          # B2 revision behind head
        ("0033_web_sessions_and_tickets", False),     # B1 revision behind head
        ("0032_data_align_mcp_idempotency", False),   # known older revision behind head
        (None, False),                                # missing revision
        ("", False),                                  # blank revision
    ],
)
def test_alembic_revision_compatibility_equal_newer_and_behind(
    db_revision: str | None,
    expected_ready: bool,
) -> None:
    code_head, known = health.load_alembic_revision_graph()
    assert code_head == "0042_project_cancelled_status"
    assert health.is_alembic_revision_compatible(db_revision, code_head, known) is expected_ready


async def test_readiness_coalesces_concurrent_requests_and_caches(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(health.settings, "health_ready_cache_ttl_seconds", 5.0)
    call_count = 0

    async def slow_ok() -> str:
        nonlocal call_count
        call_count += 1
        await asyncio.sleep(0.05)
        return "ok"

    monkeypatch.setattr(
        health,
        "build_readiness_probes",
        lambda _session: {"postgres": slow_ok},
    )
    app = _make_app_with_session(db_session)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:  # type: ignore[arg-type]
        responses = await asyncio.gather(*[client.get("/health/ready") for _ in range(5)])
        assert all(r.status_code == 200 for r in responses)
        assert call_count == 1
        cached = await client.get("/health/ready")
        assert cached.status_code == 200
        assert call_count == 1


async def test_readiness_real_production_probes_check_fonts_upload_secret_and_ffprobe(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.adapters.media import ffmpeg_assembler
    from app.application import direct_uploads

    monkeypatch.setattr(health.settings, "health_ready_cache_ttl_seconds", 0.0)
    monkeypatch.setattr(health.settings, "environment", "development")
    dev_probes = health.build_readiness_probes(db_session)
    assert "subtitle_fonts" in dev_probes
    assert "direct_upload_signing_secret" in dev_probes
    assert "ffprobe" in dev_probes
    assert await dev_probes["subtitle_fonts"]() == "skipped"
    assert await dev_probes["direct_upload_signing_secret"]() == "skipped"
    assert await dev_probes["ffprobe"]() == "skipped"

    monkeypatch.setattr(health.settings, "environment", "production")
    monkeypatch.setattr(health.settings, "web_session_secret", None)
    monkeypatch.setattr(health.settings, "web_session_secret_previous", None)
    monkeypatch.setattr(health.settings, "resource_ticket_secret", None)
    monkeypatch.setattr(
        ffmpeg_assembler,
        "verify_chinese_subtitle_font_sync",
        lambda *_a, **_kw: (_ for _ in ()).throw(
            ffmpeg_assembler.SubtitleFontMissingError("missing font")
        ),
    )
    monkeypatch.setattr(health.shutil, "which", lambda _cmd: None)
    prod_probes = health.build_readiness_probes(db_session)
    with pytest.raises(ffmpeg_assembler.SubtitleFontMissingError):
        await prod_probes["subtitle_fonts"]()
    with pytest.raises(RuntimeError):
        await prod_probes["direct_upload_signing_secret"]()
    with pytest.raises(RuntimeError):
        await prod_probes["ffprobe"]()

    monkeypatch.setattr(
        health.settings, "resource_ticket_secret", SecretStr("r" * 32)
    )
    monkeypatch.setattr(
        ffmpeg_assembler,
        "verify_chinese_subtitle_font_sync",
        lambda *_a, **_kw: "Noto Sans CJK SC",
    )
    monkeypatch.setattr(health.shutil, "which", lambda cmd: "/usr/local/bin/ffprobe" if cmd == "ffprobe" else None)
    direct_uploads.validate_direct_upload_signing_secret(health.settings)
    assert await prod_probes["subtitle_fonts"]() == "ok"
    assert await prod_probes["direct_upload_signing_secret"]() == "ok"
    assert await prod_probes["ffprobe"]() == "ok"
