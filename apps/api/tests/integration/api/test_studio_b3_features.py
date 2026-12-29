"""Comprehensive B3 integration tests covering all 7 coordinator requirements & 10 criteria."""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.session import get_db_session
from app.adapters.db.tenant_guard import bind_session_tenant
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.db.video_shot_models import VideoProjectShotVersionRecord
from app.adapters.db.video_shot_repository import VideoShotRepository
from app.adapters.identity.rate_limiter import InMemoryProvisioningRateLimiter
from app.adapters.identity.web_rate_limiter import InMemoryWebAuthRateLimiter
from app.application.direct_uploads import UPLOAD_EXPIRES_HEADER
from app.domain.identity.web_session import WEB_SESSION_COOKIE_NAME
from app.domain.video.consistency import resolve_provider_duration
from app.domain.video.contracts import video_route
from app.domain.video.projects import VideoProjectStatus, VideoStepStatus
from app.domain.video.scenes import SceneKey, StepKey
from app.domain.video.shots import ShotStatus
from app.domain.video.stream_events import EVENT_SHOT_PROGRESS, EVENT_SHOT_UPDATED
from app.main import create_app
from app.settings import settings
from tests.helpers.local_oidc import LocalTestWebOidcProvider
from tests.helpers.rate_limit_clock import pin_studio_rate_limit_clock
from tests.integration.api.conftest import (
    TEST_IDENTITY_HASH_KEY,
    TEST_RESOURCE_TICKET_SECRET,
    seed_bearer_identity,
)
from tests.integration.api.test_web_session_auth import (
    HTTPS_ORIGIN,
    WEB_SESSION_SECRET,
    _build_web_app,
    _complete_login,
)

_FORBIDDEN_SELLER_KEYS = frozenset(
    {
        "provider",
        "model",
        "model_id",
        "task_id",
        "external_task_id",
        "estimated_cost_cny",
        "cost_per_credit_cny",
        "unit_price",
        "storage_path",
        "object_key",
    }
)


def _assert_no_forbidden_keys(node: Any, path: str = "$") -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            assert key not in _FORBIDDEN_SELLER_KEYS, f"Forbidden key {key!r} leaked at {path}"
            _assert_no_forbidden_keys(value, f"{path}.{key}")
    elif isinstance(node, list):
        for idx, item in enumerate(node):
            _assert_no_forbidden_keys(item, f"{path}[{idx}]")


def _csrf(csrf_token: str, *, idem: str | None = None) -> dict[str, str]:
    headers = {"Origin": HTTPS_ORIGIN, "X-CSRF-Token": csrf_token}
    if idem is not None:
        headers["Idempotency-Key"] = idem
    return headers


async def _setup_committed_app(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[Any, async_sessionmaker[AsyncSession], Any, LocalTestWebOidcProvider]:
    """Create app backed by real committed PG sessions (required for live SSE logout tests)."""
    db_url = os.environ.get("TEST_DATABASE_URL") or os.environ.get("REM_DATABASE_URL")
    assert db_url, "TEST_DATABASE_URL is required"
    engine = create_async_engine(db_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    provider = LocalTestWebOidcProvider()

    monkeypatch.setattr(settings, "environment", "test")
    monkeypatch.setattr(settings, "break_glass_access_enabled", False)
    monkeypatch.setattr(settings, "identity_hash_key", SecretStr(TEST_IDENTITY_HASH_KEY))
    monkeypatch.setattr(
        settings, "resource_ticket_secret", SecretStr(TEST_RESOURCE_TICKET_SECRET)
    )
    monkeypatch.setattr(settings, "sage_web_auth_enabled", True)
    monkeypatch.setattr(settings, "sage_web_oidc_public_client", False)
    monkeypatch.setattr(settings, "sage_web_oidc_issuer", provider.issuer)
    monkeypatch.setattr(settings, "sage_web_oidc_auth_endpoint", provider.auth_endpoint)
    monkeypatch.setattr(settings, "sage_web_oidc_token_endpoint", provider.token_endpoint)
    monkeypatch.setattr(settings, "sage_web_oidc_jwks_uri", provider.jwks_uri)
    monkeypatch.setattr(settings, "sage_web_oidc_client_id", provider.client_id)
    monkeypatch.setattr(
        settings, "sage_web_oidc_client_secret", SecretStr(provider.client_secret)
    )
    monkeypatch.setattr(settings, "sage_web_oidc_audience", provider.audience)
    monkeypatch.setattr(settings, "sage_web_oidc_redirect_uri", provider.redirect_uri)
    monkeypatch.setattr(settings, "web_session_secret", SecretStr(WEB_SESSION_SECRET))
    monkeypatch.setattr(settings, "web_session_secret_previous", None)
    monkeypatch.setattr(settings, "web_allowed_origins", HTTPS_ORIGIN)
    monkeypatch.setattr(settings, "web_ticket_auth_enabled", False)
    monkeypatch.setattr(settings, "sage_desktop_oidc_issuer", provider.issuer)
    monkeypatch.setattr(settings, "sage_desktop_oidc_jwks_uri", provider.jwks_uri)
    monkeypatch.setattr(settings, "sage_desktop_oidc_audience", provider.audience)
    monkeypatch.setattr(settings, "sage_desktop_oidc_client_id", None)

    app = create_app()
    app.state.jwks_client = provider.build_jwks_client()
    app.state.web_jwks_client = provider.build_jwks_client()
    app.state.web_oidc_token_client = provider.build_token_client()
    app.state.provisioning_rate_limiter = InMemoryProvisioningRateLimiter()
    app.state.web_auth_rate_limiter = InMemoryWebAuthRateLimiter()

    def sse_opener() -> AsyncSession:
        return factory()

    app.state.sse_session_opener = sse_opener

    async def override_session() -> AsyncIterator[AsyncSession]:
        async with factory() as s:
            yield s

    app.dependency_overrides[get_db_session] = override_session
    return app, factory, engine, provider


async def _seed_and_login_tenant(
    app: Any,
    factory: async_sessionmaker[AsyncSession],
    provider: LocalTestWebOidcProvider,
    *,
    role: str = "owner",
    label: str = "tenant",
) -> tuple[UUID, UUID, str, str, str]:
    tenant_id = uuid4()
    billing_id = uuid4()
    suffix = uuid4().hex[:10]
    user_id = f"usr-{label}-{suffix}"
    sub = f"sub-{label}-{suffix}"
    email = f"{label}-{suffix}@example.test"
    async with factory() as seed_session, seed_session.begin():
        await seed_bearer_identity(
            seed_session,
            tenant_id=tenant_id,
            billing_account_id=billing_id,
            user_id=user_id,
            issuer=provider.issuer,
            subject=sub,
            email=email,
            role=role,
            hash_key=TEST_IDENTITY_HASH_KEY.encode("utf-8"),
        )
    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        code, state, _nonce = await _complete_login(client, provider, sub=sub, email=email)
        r_cb = await client.get(
            "/api/v1/auth/callback",
            params={"code": code, "state": state},
            follow_redirects=False,
        )
        assert r_cb.status_code == 302
        sid = r_cb.cookies.get(WEB_SESSION_COOKIE_NAME)
        assert sid
        client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
        r_csrf = await client.get("/api/v1/auth/csrf")
        assert r_csrf.status_code == 200
        csrf = r_csrf.json()["csrf_token"]
    return tenant_id, billing_id, sub, sid, csrf


async def _run_raw_sse(
    app: Any,
    path: str,
    *,
    cookie: str,
    query: str = "",
    headers: list[tuple[bytes, bytes]] | None = None,
    chunk_queue: asyncio.Queue[bytes | None],
    meta_queue: asyncio.Queue[tuple[int, dict[str, str]]],
) -> None:
    hdrs: list[tuple[bytes, bytes]] = [
        (b"host", b"video.sagegogo.com"),
        (b"cookie", f"{WEB_SESSION_COOKIE_NAME}={cookie}".encode()),
    ]
    if headers:
        hdrs.extend(headers)
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "https",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": query.encode("ascii"),
        "root_path": "",
        "headers": hdrs,
        "client": ("127.0.0.1", 12345),
        "server": ("video.sagegogo.com", 443),
        "state": {},
    }

    async def receive() -> dict[str, Any]:
        await asyncio.sleep(3600)
        return {"type": "http.disconnect"}

    async def send(msg: dict[str, Any]) -> None:
        if msg["type"] == "http.response.start":
            resp_headers = {
                k.decode("latin1").lower(): v.decode("latin1")
                for k, v in msg.get("headers", [])
            }
            await meta_queue.put((int(msg["status"]), resp_headers))
        elif msg["type"] == "http.response.body":
            body = msg.get("body", b"")
            if body:
                await chunk_queue.put(body)
            if not msg.get("more_body", False):
                await chunk_queue.put(None)

    try:
        await app(scope, receive, send)
    finally:
        await chunk_queue.put(None)


async def test_sse_logout_closes_open_stream_resume_cap_and_tenant_404(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Req #1 & Acceptance #3: live logout closes SSE on next heartbeat, resume, 429 cap, 404."""
    monkeypatch.setattr(settings, "studio_sse_heartbeat_seconds", 0.15)
    monkeypatch.setattr(settings, "studio_sse_poll_interval_seconds", 0.05)
    monkeypatch.setattr(settings, "studio_sse_max_lifetime_seconds", 30.0)
    monkeypatch.setattr(settings, "studio_max_concurrent_sse_per_tenant", 1)

    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    try:
        tid_a, _ba, _suba, sid_a, csrf_a = await _seed_and_login_tenant(
            app, factory, provider, label="ssea"
        )
        _tid_b, _bb, _subb, sid_b, _csrf_b = await _seed_and_login_tenant(
            app, factory, provider, label="sseb"
        )

        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid_a)
            p = await client.post(
                "/api/v1/studio/video-projects",
                headers=_csrf(csrf_a, idem="sse-feat-proj"),
                json={"title": "SSE Live", "target_duration_seconds": 15, "aspect_ratio": "9:16"},
            )
            assert p.status_code == 201
            project_id = UUID(p.json()["id"])

            # Cross-tenant SSE returns 404.
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid_b)
            r_other = await client.get(f"/api/v1/video-projects/{project_id}/events/stream")
            assert r_other.status_code == 404

        # Append events #2 and #3 for Last-Event-ID / after_sequence resume checks.
        async with factory() as s, s.begin():
            bind_session_tenant(s, tid_a)
            shot_repo = VideoShotRepository(s, tenant_id=tid_a)
            await shot_repo.append_stream_event(project_id, EVENT_SHOT_PROGRESS, {"position": 1})
            await shot_repo.append_stream_event(project_id, EVENT_SHOT_UPDATED, {"position": 1})

        # Open live SSE stream resuming from Last-Event-ID: 1 (must receive seq 2 & 3 only).
        chunks: asyncio.Queue[bytes | None] = asyncio.Queue()
        meta: asyncio.Queue[tuple[int, dict[str, str]]] = asyncio.Queue()
        sse_task = asyncio.create_task(
            _run_raw_sse(
                app,
                f"/api/v1/video-projects/{project_id}/events/stream",
                cookie=sid_a,
                headers=[(b"last-event-id", b"1")],
                chunk_queue=chunks,
                meta_queue=meta,
            )
        )
        status_code, resp_headers = await asyncio.wait_for(meta.get(), timeout=2.0)
        assert status_code == 200
        assert "text/event-stream" in resp_headers["content-type"]
        assert resp_headers["x-accel-buffering"] == "no"
        assert "no-cache" in resp_headers["cache-control"]

        # Wait until events 2, 3 and first keep-alive heartbeat arrive.
        collected = b""
        while b": keep-alive" not in collected:
            item = await asyncio.wait_for(chunks.get(), timeout=2.0)
            assert item is not None, "SSE stream closed prematurely before heartbeat"
            collected += item
        decoded = collected.decode("utf-8")
        assert "id: 1\n" not in decoded
        assert "id: 2\n" in decoded
        assert "id: 3\n" in decoded

        # While stream #1 holds the tenant lease (max=1), stream #2 gets 429 + Retry-After.
        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid_a)
            r_cap = await client.get(f"/api/v1/video-projects/{project_id}/events/stream")
            assert r_cap.status_code == 429
            assert r_cap.json()["code"] == "RATE_LIMITED"
            assert "retry-after" in r_cap.headers

            # Logout mid-stream: SSE MUST close on the next heartbeat (well under 30s lifetime).
            r_logout = await client.post("/api/v1/auth/logout", headers=_csrf(csrf_a))
            assert r_logout.status_code == 200

        await asyncio.wait_for(sse_task, timeout=2.0)
    finally:
        await engine.dispose()


async def test_credits_estimate_shot_durations_validation_and_sanitization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Req #2: shot_durations rules, B2 rounding parity, and zero cost/provider/model leaks."""
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    try:
        _tid, _bid, _sub, sid, csrf = await _seed_and_login_tenant(
            app, factory, provider, label="cred"
        )
        model_id = video_route(SceneKey.S1_PRODUCT_DIRECT).primary
        from app.domain.billing.sell_price_card import get_default_sell_price_card_registry

        expected_total = (
            get_default_sell_price_card_registry()
            .quote_video_project(
                shot_provider_durations=[int(resolve_provider_duration(model_id, 3.0))] * 5,
                aspect_ratio="9:16",
                quality_tier="standard",
                include_voiceover=False,
            )
            .credits
        )
        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
            ok = await client.post(
                "/api/v1/credits/estimate",
                headers=_csrf(csrf),
                json={
                    "target_duration_seconds": 15,
                    "aspect_ratio": "9:16",
                    "shot_count": 5,
                    "quality_tier": "standard",
                    "include_voiceover": False,
                    "shot_durations": [3, 3, 3, 3, 3],
                },
            )
            assert ok.status_code == 200
            body = ok.json()
            _assert_no_forbidden_keys(body)
            raw_lower = ok.text.lower()
            for leaked in ("seedance", "minimax", "hailuo", "kling", "doubao", "cost_per", "cny"):
                assert leaked not in raw_lower, f"Leaked {leaked!r} in estimate response"
            assert body["estimated_credits"] == expected_total
            assert body["provisional"] is True
            assert body["price_card_version"] == "sell-provisional-v1"
            assert isinstance(body["available_credits"], int)
            assert isinstance(body["sufficient_balance"], bool)
            assert body["sufficient_balance"] is (body["available_credits"] >= expected_total)

            # Invalid shot_durations vectors -> all 422.
            for bad in (
                {"shot_count": 2, "shot_durations": [0, 15]},  # < 1
                {"shot_count": 1, "shot_durations": [16]},     # > 15
                {"shot_count": 2, "shot_durations": [5, 5, 5]},  # len != shot_count
                {"shot_count": 3, "shot_durations": [5, 5, 4]},  # sum != 15
            ):
                r_bad = await client.post(
                    "/api/v1/credits/estimate",
                    headers=_csrf(csrf),
                    json={
                        "target_duration_seconds": 15,
                        "aspect_ratio": "9:16",
                        "quality_tier": "standard",
                        "include_voiceover": False,
                        **bad,
                    },
                )
                assert r_bad.status_code == 422, f"Expected 422 for {bad}, got {r_bad.status_code}"
    finally:
        await engine.dispose()


async def test_budget_override_e2e_and_guardrails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Req #3: 422 SHOT_PROVIDER_DURATION_EXCEEDS_CAP -> budget-override -> same shot passes."""
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    try:
        _tid, _bid, _sub, sid, csrf = await _seed_and_login_tenant(
            app, factory, provider, label="ovrd"
        )
        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
            p = await client.post(
                "/api/v1/studio/video-projects",
                headers=_csrf(csrf, idem="ovrd-proj"),
                json={"title": "Override Demo", "target_duration_seconds": 15, "aspect_ratio": "9:16"},
            )
            assert p.status_code == 201
            pid = p.json()["id"]

            # Two 15s shots fit inside derived 42s cap (30s <= 42s).
            for idx in (1, 2):
                r = await client.post(
                    f"/api/v1/video-projects/{pid}/shots",
                    headers=_csrf(csrf),
                    json={"visual_prompt": f"Shot {idx}", "duration_seconds": 15},
                )
                assert r.status_code == 201

            # Third 15s shot hits 45s > 42s -> 422 SHOT_PROVIDER_DURATION_EXCEEDS_CAP.
            blocked = await client.post(
                f"/api/v1/video-projects/{pid}/shots",
                headers=_csrf(csrf),
                json={"visual_prompt": "Shot 3", "duration_seconds": 15},
            )
            assert blocked.status_code == 422
            assert blocked.json()["code"] == "SHOT_PROVIDER_DURATION_EXCEEDS_CAP"

            # Unconfirmed -> 422.
            r_unconf = await client.post(
                f"/api/v1/video-projects/{pid}/budget-override",
                headers=_csrf(csrf, idem="ovrd-unconf"),
                json={"confirmed": False, "additional_video_seconds": 10, "reason": "test"},
            )
            assert r_unconf.status_code == 422
            assert r_unconf.json()["code"] == "BUDGET_OVERRIDE_NOT_CONFIRMED"

            # No-op / zero delta -> 422 BUDGET_OVERRIDE_CANNOT_TIGHTEN.
            r_tight = await client.post(
                f"/api/v1/video-projects/{pid}/budget-override",
                headers=_csrf(csrf, idem="ovrd-tight"),
                json={"confirmed": True, "additional_video_seconds": 0, "reason": "tighten"},
            )
            assert r_tight.status_code == 422
            assert r_tight.json()["code"] == "BUDGET_OVERRIDE_CANNOT_TIGHTEN"

            # Exceeding 2x derived ceiling (42 * 2 = 84) -> 422.
            r_cap = await client.post(
                f"/api/v1/video-projects/{pid}/budget-override",
                headers=_csrf(csrf, idem="ovrd-2x"),
                json={"confirmed": True, "additional_video_seconds": 100, "reason": "too much"},
            )
            assert r_cap.status_code == 422
            assert r_cap.json()["code"] == "BUDGET_OVERRIDE_EXCEEDS_SAFETY_CAP"

            # Confirm +10s -> 52s ceiling; response has zero cost/provider keys.
            r_ok = await client.post(
                f"/api/v1/video-projects/{pid}/budget-override",
                headers=_csrf(csrf, idem="ovrd-ok-1"),
                json={"confirmed": True, "additional_video_seconds": 10, "reason": "seller ok"},
            )
            assert r_ok.status_code == 200
            _assert_no_forbidden_keys(r_ok.json())
            assert r_ok.json()["max_video_seconds"] == 52.0

            # Same third 15s shot now succeeds!
            passed = await client.post(
                f"/api/v1/video-projects/{pid}/shots",
                headers=_csrf(csrf),
                json={"visual_prompt": "Shot 3", "duration_seconds": 15},
            )
            assert passed.status_code == 201

            # Second widen supersedes first (52 + 5 = 57).
            r_ok2 = await client.post(
                f"/api/v1/video-projects/{pid}/budget-override",
                headers=_csrf(csrf, idem="ovrd-ok-2"),
                json={"confirmed": True, "additional_video_seconds": 5, "reason": "more room"},
            )
            assert r_ok2.status_code == 200
            assert r_ok2.json()["max_video_seconds"] == 57.0

            # Operator 0=forbidden cannot be overridden -> 403.
            monkeypatch.setattr(settings, "video_project_budget_max_video_seconds", 0.0)
            r_zero = await client.post(
                f"/api/v1/video-projects/{pid}/budget-override",
                headers=_csrf(csrf, idem="ovrd-zero"),
                json={"confirmed": True, "additional_video_seconds": 5, "reason": "bypass zero"},
            )
            assert r_zero.status_code == 403
            assert r_zero.json()["code"] == "BUDGET_OVERRIDE_FORBIDDEN_BY_ZERO_CAP"
    finally:
        await engine.dispose()


async def test_cancel_nullable_ledger_completed_409_and_reconciling_retry_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Req #4 & Acceptance #4: null when no ledger, real sum when present, 409 finished, reconciling."""
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    try:
        tid, _bid, _sub, sid, csrf = await _seed_and_login_tenant(
            app, factory, provider, label="cncl"
        )
        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
            # 1. No ledger entries -> credits_released_total is None (not fake 0).
            p1 = await client.post(
                "/api/v1/studio/video-projects",
                headers=_csrf(csrf, idem="cncl-p1"),
                json={"title": "No Ledger", "target_duration_seconds": 15, "aspect_ratio": "9:16"},
            )
            pid1 = p1.json()["id"]
            c1 = await client.post(f"/api/v1/video-projects/{pid1}/cancel", headers=_csrf(csrf))
            assert c1.status_code == 200
            assert c1.json()["credits_released_total"] is None

            # 2. Real ledger release entry -> returns real integer sum (42).
            p2 = await client.post(
                "/api/v1/studio/video-projects",
                headers=_csrf(csrf, idem="cncl-p2"),
                json={"title": "With Ledger", "target_duration_seconds": 15, "aspect_ratio": "9:16"},
            )
            pid2 = UUID(p2.json()["id"])
            async with factory() as s, s.begin():
                bind_session_tenant(s, tid)
                await PointsLedgerRepository(s, tenant_id=tid).append_entry(
                    entry_id=uuid4(),
                    reservation_id=uuid4(),
                    idempotency_key=f"rel-{uuid4().hex}",
                    entry_type="release",
                    scope_type="video_project",
                    operation="video",
                    provider="seedance",
                    model="doubao-seedance-1-5-pro-251215",
                    price_card_version="v1",
                    pricing_mode="synthetic",
                    live_charge_applied=False,
                    credits=42,
                    estimated_cost_cny=Decimal("0.420000"),
                    cost_per_credit_cny=Decimal("0.010000"),
                    units={"seconds": 4.0},
                    outcome="released",
                    project_id=pid2,
                )
            c2 = await client.post(f"/api/v1/video-projects/{pid2}/cancel", headers=_csrf(csrf))
            assert c2.status_code == 200
            assert c2.json()["credits_released_total"] == 42

            # 3. Completed project -> 409 RUN_FINISHED.
            p3 = await client.post(
                "/api/v1/studio/video-projects",
                headers=_csrf(csrf, idem="cncl-p3"),
                json={"title": "Done", "target_duration_seconds": 15, "aspect_ratio": "9:16"},
            )
            pid3 = UUID(p3.json()["id"])
            async with factory() as s, s.begin():
                bind_session_tenant(s, tid)
                await s.execute(
                    text("UPDATE video_projects SET status = :st WHERE id = :pid"),
                    {"st": VideoProjectStatus.COMPLETED.value, "pid": pid3},
                )
            c3 = await client.post(f"/api/v1/video-projects/{pid3}/cancel", headers=_csrf(csrf))
            assert c3.status_code == 409
            assert c3.json()["code"] == "RUN_FINISHED"

            # 4. Reconciling shot blocks retry (regenerate) with 409.
            p4 = await client.post(
                "/api/v1/studio/video-projects",
                headers=_csrf(csrf, idem="cncl-p4"),
                json={"title": "Reconciling", "target_duration_seconds": 15, "aspect_ratio": "9:16"},
            )
            pid4 = UUID(p4.json()["id"])
            sh = await client.post(
                f"/api/v1/video-projects/{pid4}/shots",
                headers=_csrf(csrf),
                json={"visual_prompt": "Cup", "duration_seconds": 5},
            )
            shot_id = UUID(sh.json()["id"])
            async with factory() as s, s.begin():
                bind_session_tenant(s, tid)
                ver_id = uuid4()
                now = datetime.now(UTC)
                s.add(
                    VideoProjectShotVersionRecord(
                        id=ver_id,
                        shot_id=shot_id,
                        project_id=pid4,
                        version_number=1,
                        status=ShotStatus.RECONCILING.value,
                        prompt_snapshot="Cup",
                        voiceover_snapshot="",
                        caption_snapshot="",
                        duration_seconds=5,
                        bound_fact_ids_snapshot=[],
                        input_digest="a" * 64,
                        idempotency_key=f"idem-{uuid4().hex}",
                        credits_reserved=10,
                        credits_settled=0,
                        credits_released=0,
                        created_at=now,
                        updated_at=now,
                    )
                )
                await s.flush()
                await s.execute(
                    text(
                        "UPDATE video_project_shots "
                        "SET status = 'reconciling', current_version_id = :vid, "
                        "current_version_number = 1 WHERE id = :sid"
                    ),
                    {"vid": ver_id, "sid": shot_id},
                )
            retry = await client.post(
                f"/api/v1/video-projects/{pid4}/shots/{shot_id}/regenerate",
                headers=_csrf(csrf, idem="cncl-retry"),
            )
            assert retry.status_code == 409
    finally:
        await engine.dispose()


async def test_direct_uploads_negative_vectors_verified_gate_and_rate_limit(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Req #6 & Acceptance #6: oversized, HLS disguised, bad sig, unverified ref, PUT 429, alias 403."""
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    monkeypatch.setattr(settings, "studio_upload_image_max_bytes", 200)
    monkeypatch.setattr(settings, "studio_high_cost_rate_limit_per_minute", 4)
    pin_studio_rate_limit_clock(monkeypatch)
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    try:
        _tid, _bid, _sub, sid, csrf = await _seed_and_login_tenant(
            app, factory, provider, label="upld"
        )
        png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
            # Oversized -> 413.
            big = await client.post(
                "/api/v1/uploads",
                headers=_csrf(csrf),
                json={
                    "filename": "huge.png",
                    "content_type": "image/png",
                    "size_bytes": 500,
                    "purpose": "product_image",
                },
            )
            assert big.status_code == 413
            assert big.json()["code"] == "UPLOAD_TOO_LARGE"

            # Disguised HLS playlist as video/mp4 -> 422 UPLOAD_CONTENT_MISMATCH.
            hls = b"#EXTM3U\n#EXT-X-VERSION:3\n#EXTINF:5.0,\nhttp://evil/seg.ts\n"
            init_v = await client.post(
                "/api/v1/uploads",
                headers=_csrf(csrf),
                json={
                    "filename": "fake.mp4",
                    "content_type": "video/mp4",
                    "size_bytes": len(hls),
                    "purpose": "reference_video",
                },
            )
            assert init_v.status_code == 201
            v_info = init_v.json()
            put_hls = await client.put(
                v_info["upload_url"],
                headers=v_info["required_headers"],
                content=hls,
            )
            assert put_hls.status_code == 200
            comp_hls = await client.post(
                f"/api/v1/uploads/{v_info['upload_id']}/complete",
                headers=_csrf(csrf),
                json={},
            )
            assert comp_hls.status_code == 422
            assert comp_hls.json()["code"] == "UPLOAD_CONTENT_MISMATCH"

            # Desktop alias on PUT /uploads/{id}/content -> 403.
            r_alias = await client.put(
                f"/api/desktop/v1/uploads/{v_info['upload_id']}/content",
                headers=v_info["required_headers"],
                content=hls,
            )
            assert r_alias.status_code == 403

            # Expired signature -> 401.
            expired_hdrs = {
                **v_info["required_headers"],
                UPLOAD_EXPIRES_HEADER: str(int((datetime.now(UTC) - timedelta(hours=1)).timestamp())),
            }
            r_exp = await client.put(v_info["upload_url"], headers=expired_hdrs, content=hls)
            assert r_exp.status_code == 401

            # Unverified upload rejected by intents(product_media) and POST /studio/products.
            init_img = await client.post(
                "/api/v1/uploads",
                headers=_csrf(csrf),
                json={
                    "filename": "prod.png",
                    "content_type": "image/png",
                    "size_bytes": len(png),
                    "purpose": "product_image",
                },
            )
            assert init_img.status_code == 201
            img_info = init_img.json()
            img_id = img_info["upload_id"]

            r_intent_unv = await client.post(
                "/api/v1/studio/intents",
                headers=_csrf(csrf, idem="upld-unv-intent"),
                json={
                    "intent_kind": "product_media",
                    "upload_ids": [img_id],
                    "target_duration_seconds": 15,
                    "aspect_ratio": "9:16",
                },
            )
            assert r_intent_unv.status_code == 422
            assert r_intent_unv.json()["code"] == "UPLOAD_NOT_VERIFIED"

            r_prod_unv = await client.post(
                "/api/v1/studio/products",
                headers=_csrf(csrf),
                json={"title": "Bad Prod", "upload_ids": [img_id], "facts": []},
            )
            assert r_prod_unv.status_code == 422
            assert r_prod_unv.json()["code"] == "UPLOAD_NOT_VERIFIED"

            # PUT content counts against uploads high-cost rate limit bucket (limit=4 hit above:
            # oversized 413 POST + valid video POST + HLS PUT + img POST all retain committed counts).
            r_rl = await client.put(
                img_info["upload_url"],
                headers=img_info["required_headers"],
                content=png,
            )
            assert r_rl.status_code == 429
            assert "retry-after" in r_rl.headers

            # Raise rate limit and verify a verified upload IS accepted by intents & products.
            monkeypatch.setattr(settings, "studio_high_cost_rate_limit_per_minute", 20)
            put_ok = await client.put(
                img_info["upload_url"],
                headers=img_info["required_headers"],
                content=png,
            )
            assert put_ok.status_code == 200
            comp_ok = await client.post(
                f"/api/v1/uploads/{img_id}/complete",
                headers=_csrf(csrf),
                json={},
            )
            assert comp_ok.status_code == 200
            assert comp_ok.json()["verified"] is True

            r_intent_ok = await client.post(
                "/api/v1/studio/intents",
                headers=_csrf(csrf, idem="upld-ver-intent"),
                json={
                    "intent_kind": "product_media",
                    "upload_ids": [img_id],
                    "idea_text": "便携随行杯",
                    "target_duration_seconds": 15,
                    "aspect_ratio": "9:16",
                },
            )
            assert r_intent_ok.status_code == 201
            assert r_intent_ok.json()["proposed_fact_count"] >= 1

            r_prod_ok = await client.post(
                "/api/v1/studio/products",
                headers=_csrf(csrf),
                json={"title": "Verified Prod", "upload_ids": [img_id], "facts": []},
            )
            assert r_prod_ok.status_code == 201
    finally:
        await engine.dispose()


async def test_cross_tenant_404_isolation_and_rate_limit_isolation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Req #5 & Acceptance #8: Tenant B gets 404 on Tenant A resources & unaffected by A's 429."""
    monkeypatch.setattr(settings, "studio_write_rate_limit_per_minute", 2)
    pin_studio_rate_limit_clock(monkeypatch)
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    try:
        _tid_a, _ba, _suba, sid_a, csrf_a = await _seed_and_login_tenant(
            app, factory, provider, label="isoa"
        )
        _tid_b, _bb, _subb, sid_b, csrf_b = await _seed_and_login_tenant(
            app, factory, provider, label="isob"
        )
        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid_a)
            p = await client.post(
                "/api/v1/studio/video-projects",
                headers=_csrf(csrf_a, idem="iso-proj-a"),
                json={"title": "Tenant A", "target_duration_seconds": 15, "aspect_ratio": "9:16"},
            )
            assert p.status_code == 201
            pid_a = p.json()["id"]

            sh = await client.post(
                f"/api/v1/video-projects/{pid_a}/shots",
                headers=_csrf(csrf_a),
                json={"visual_prompt": "A", "duration_seconds": 5},
            )
            assert sh.status_code == 201
            shot_a = sh.json()["id"]

            # Tenant A hits 429 on 3rd write.
            rl = await client.post(
                f"/api/v1/video-projects/{pid_a}/shots",
                headers=_csrf(csrf_a),
                json={"visual_prompt": "A2", "duration_seconds": 5},
            )
            assert rl.status_code == 429
            assert "retry-after" in rl.headers

            # Tenant B is NOT affected by Tenant A's 429.
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid_b)
            pb = await client.post(
                "/api/v1/studio/video-projects",
                headers=_csrf(csrf_b, idem="iso-proj-b"),
                json={"title": "Tenant B", "target_duration_seconds": 15, "aspect_ratio": "9:16"},
            )
            assert pb.status_code == 201

            # Tenant B gets 404 on Tenant A's project, shots, SSE, upload complete, media asset.
            for method, path, body in (
                ("GET", f"/api/v1/studio/video-projects/{pid_a}", None),
                ("GET", f"/api/v1/video-projects/{pid_a}/shots", None),
                ("PATCH", f"/api/v1/video-projects/{pid_a}/shots/{shot_a}", {"caption_text": "x"}),
                ("GET", f"/api/v1/video-projects/{pid_a}/events/stream", None),
                ("POST", f"/api/v1/uploads/{uuid4()}/complete", {}),
                ("GET", f"/api/v1/studio/media-assets/{uuid4()}", None),
            ):
                resp = await client.request(
                    method,
                    path,
                    headers=_csrf(csrf_b) if method in {"POST", "PATCH"} else None,
                    json=body,
                )
                assert resp.status_code == 404, f"Expected 404 for {method} {path}, got {resp.status_code}"
    finally:
        await engine.dispose()


async def test_member_role_gates_and_web_vs_desktop_storyboard_approval(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Q3-A: web member passes creation gate & storyboard approval; desktop Bearer member gets 403."""
    provider = LocalTestWebOidcProvider()
    app, factory = await _build_web_app(db_session, monkeypatch, provider)
    monkeypatch.setattr(settings, "sage_desktop_oidc_issuer", provider.issuer)
    monkeypatch.setattr(settings, "sage_desktop_oidc_jwks_uri", provider.jwks_uri)
    monkeypatch.setattr(settings, "sage_desktop_oidc_audience", provider.audience)
    monkeypatch.setattr(settings, "sage_desktop_oidc_client_id", None)
    app.state.jwks_client = provider.build_jwks_client()

    tid = uuid4()
    bid = uuid4()
    sub = f"sub-mem-{uuid4().hex[:8]}"
    email = f"{sub}@example.test"
    async with factory() as s:
        await seed_bearer_identity(
            s,
            tenant_id=tid,
            billing_account_id=bid,
            user_id=sub,
            issuer=provider.issuer,
            subject=sub,
            email=email,
            role="member",
            hash_key=TEST_IDENTITY_HASH_KEY.encode("utf-8"),
        )
        await s.commit()

    bearer_tok = provider.oidc.sign(
        sub=sub,
        email=email,
        email_verified=True,
        scope="desktop.governance.write desktop.commerce.read desktop.store",
    )

    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        code, state, _nonce = await _complete_login(client, provider, sub=sub, email=email)
        r_cb = await client.get(
            "/api/v1/auth/callback",
            params={"code": code, "state": state},
            follow_redirects=False,
        )
        sid = r_cb.cookies.get(WEB_SESSION_COOKIE_NAME)
        assert sid
        client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
        csrf = (await client.get("/api/v1/auth/csrf")).json()["csrf_token"]

        # Web member passes creation gate auth (reaches domain logic -> 409, not 403 ROLE_FORBIDDEN).
        p = await client.post(
            "/api/v1/studio/video-projects",
            headers=_csrf(csrf, idem="mem-gate-proj"),
            json={"title": "Member Gate", "target_duration_seconds": 15, "aspect_ratio": "9:16"},
        )
        assert p.status_code == 201
        r_gate = await client.post(
            f"/api/v1/video-projects/{p.json()['id']}/gates/script",
            headers=_csrf(csrf),
            json={"decision": "approved"},
        )
        assert r_gate.status_code != 403

        # Web member passes storyboard approval auth (404 missing storyboard, NOT 403 ROLE_FORBIDDEN).
        sb_id = uuid4()
        r_web_sb = await client.post(
            f"/api/v1/storyboards/{sb_id}/approval-events",
            headers=_csrf(csrf, idem="mem-web-sb"),
            json={"decision": "approved", "rationale": "ok"},
        )
        assert r_web_sb.status_code != 403

        # Desktop Bearer member MUST still receive 403 ROLE_FORBIDDEN.
        client.cookies.clear()
        r_desk_sb = await client.post(
            f"/api/desktop/v1/storyboards/{sb_id}/approval-events",
            headers={
                "Authorization": f"Bearer {bearer_tok}",
                "X-Billing-Account": str(bid),
                "Idempotency-Key": "mem-desk-sb",
            },
            json={"decision": "approved", "rationale": "ok"},
        )
        assert r_desk_sb.status_code == 403
        r_desk_direct = await client.post(
            f"/api/v1/storyboards/{sb_id}/approval-events",
            headers={
                "Authorization": f"Bearer {bearer_tok}",
                "X-Billing-Account": str(bid),
                "Idempotency-Key": "mem-desk-sb-direct",
            },
            json={"decision": "approved", "rationale": "ok"},
        )
        assert r_desk_direct.status_code == 403
        assert r_desk_direct.json()["code"] == "ROLE_FORBIDDEN"


async def test_artifact_download_inline_and_attachment_via_web_session(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Acceptance #1/#6: GET /artifact returns inline or attachment disposition via web cookie."""
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    try:
        tid, _bid, _sub, sid, csrf = await _seed_and_login_tenant(
            app, factory, provider, label="artf"
        )
        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
            p = await client.post(
                "/api/v1/studio/video-projects",
                headers=_csrf(csrf, idem="artf-proj"),
                json={"title": "Artifact", "target_duration_seconds": 15, "aspect_ratio": "9:16"},
            )
            pid = UUID(p.json()["id"])

            rel_path = f"tenants/{tid}/{pid}/final.mp4"
            full_path = tmp_path / rel_path
            full_path.parent.mkdir(parents=True, exist_ok=True)
            full_path.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 32)

            async with factory() as s, s.begin():
                bind_session_tenant(s, tid)
                repo = VideoProjectRepository(s, tenant_id=tid)
                proj = await repo.get(pid)
                assert proj is not None
                steps = list(proj.steps)
                for idx, st in enumerate(steps):
                    if st.key is StepKey.ASSEMBLE_FINAL:
                        steps[idx] = type(st)(
                            key=st.key,
                            label=st.label,
                            gate_after=st.gate_after,
                            status=VideoStepStatus.COMPLETED,
                            output={"data": {"storage_path": rel_path}},
                        )
                updated = type(proj)(
                    **{
                        **{f: getattr(proj, f) for f in proj.__slots__},
                        "steps": tuple(steps),
                        "status": VideoProjectStatus.COMPLETED,
                        "revision": proj.revision + 1,
                    }
                )
                await repo.save(updated)

            r_in = await client.get(
                f"/api/v1/video-projects/{pid}/artifact", params={"disposition": "inline"}
            )
            assert r_in.status_code == 200
            assert r_in.headers["content-disposition"].startswith("inline;")

            r_att = await client.get(
                f"/api/v1/video-projects/{pid}/artifact", params={"disposition": "attachment"}
            )
            assert r_att.status_code == 200
            assert r_att.headers["content-disposition"].startswith("attachment;")
    finally:
        await engine.dispose()


async def test_idempotency_replay_conflict_and_concurrent_project_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Acceptance #8/#9: Idempotency-Key replay/409 conflict & concurrent project 429."""
    monkeypatch.setattr(settings, "quota_default_max_concurrent_projects", 1)
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    try:
        tid, _bid, _sub, sid, csrf = await _seed_and_login_tenant(
            app, factory, provider, label="idem"
        )
        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
            body_a = {"title": "Idem A", "target_duration_seconds": 15, "aspect_ratio": "9:16"}
            r1 = await client.post(
                "/api/v1/studio/video-projects",
                headers=_csrf(csrf, idem="idem-proj-key"),
                json=body_a,
            )
            r2 = await client.post(
                "/api/v1/studio/video-projects",
                headers=_csrf(csrf, idem="idem-proj-key"),
                json=body_a,
            )
            assert r1.status_code == 201
            assert r2.status_code == 201
            assert r1.json()["id"] == r2.json()["id"]

            r_conflict = await client.post(
                "/api/v1/studio/video-projects",
                headers=_csrf(csrf, idem="idem-proj-key"),
                json={"title": "Different", "target_duration_seconds": 15, "aspect_ratio": "9:16"},
            )
            assert r_conflict.status_code == 409

            # Mark project 1 running; project 2 shot dispatch hits concurrent project cap 429.
            pid1 = UUID(r1.json()["id"])
            async with factory() as s, s.begin():
                bind_session_tenant(s, tid)
                await s.execute(
                    text("UPDATE video_projects SET status = :st WHERE id = :pid"),
                    {"st": VideoProjectStatus.RUNNING.value, "pid": pid1},
                )
            p2 = await client.post(
                "/api/v1/studio/video-projects",
                headers=_csrf(csrf, idem="idem-proj-2"),
                json={"title": "Proj 2", "target_duration_seconds": 15, "aspect_ratio": "9:16"},
            )
            assert p2.status_code == 201
            pid2 = p2.json()["id"]
            sh2 = await client.post(
                f"/api/v1/video-projects/{pid2}/shots",
                headers=_csrf(csrf),
                json={"visual_prompt": "Cap shot", "duration_seconds": 5},
            )
            assert sh2.status_code == 201
            r_cap = await client.post(
                f"/api/v1/video-projects/{pid2}/shots/generate-all",
                headers=_csrf(csrf, idem="idem-cap-gen"),
            )
            assert r_cap.status_code == 429
            assert r_cap.json()["code"] == "CONCURRENT_PROJECT_LIMIT_REACHED"
    finally:
        await engine.dispose()


async def test_rate_limit_persists_across_failed_404_and_422_requests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rework #1: failed 404/422 requests commit rate-limit counts and trigger 429 + Retry-After."""
    monkeypatch.setattr(settings, "studio_write_rate_limit_per_minute", 3)
    monkeypatch.setattr(settings, "studio_high_cost_rate_limit_per_minute", 2)
    pin_studio_rate_limit_clock(monkeypatch)
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    try:
        tid, _bid, _sub, sid, csrf = await _seed_and_login_tenant(
            app, factory, provider, label="rlfail"
        )
        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
            # 3 failed 404 cancels consume the full studio_write quota (limit=3); 4th returns 429.
            statuses = []
            last_resp = None
            for _ in range(4):
                last_resp = await client.post(
                    f"/api/v1/video-projects/{uuid4()}/cancel",
                    headers=_csrf(csrf),
                )
                statuses.append(last_resp.status_code)
            assert statuses == [404, 404, 404, 429]
            assert last_resp is not None and "retry-after" in last_resp.headers

            # Confirm PostgreSQL row persisted count == 3 (not rolled back by 404).
            async with factory() as s:
                bind_session_tenant(s, tid)
                row_count = await s.scalar(
                    text(
                        "SELECT count FROM tenant_rate_limit_windows "
                        "WHERE tenant_id = :tid AND bucket_key = 'studio_write'"
                    ),
                    {"tid": tid},
                )
                assert row_count == 3

            # 2 failed 422 intents (reference_video disabled) consume studio_high_cost (limit=2); 3rd returns 429.
            intent_statuses = []
            for idx in range(3):
                r_i = await client.post(
                    "/api/v1/studio/intents",
                    headers=_csrf(csrf, idem=f"rl-422-{idx}"),
                    json={
                        "intent_kind": "reference_video",
                        "target_duration_seconds": 15,
                        "aspect_ratio": "9:16",
                    },
                )
                intent_statuses.append(r_i.status_code)
            assert intent_statuses == [422, 422, 429]
    finally:
        await engine.dispose()


async def test_fixed_window_rate_limit_pinned_at_minute_boundary_59_9_deterministically_429(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """W3-FIX1b regression: pinning clock at xx:xx:59.9 prevents minute-boundary flakes across real sleep."""
    pinned_at = datetime(2026, 12, 29, 9, 18, 59, 900_000, tzinfo=UTC)
    pin_studio_rate_limit_clock(monkeypatch, pinned_at)
    monkeypatch.setattr(settings, "studio_write_rate_limit_per_minute", 2)
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    try:
        tid, _bid, _sub, sid, csrf = await _seed_and_login_tenant(
            app, factory, provider, label="bnd59"
        )
        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
            p = await client.post(
                "/api/v1/studio/video-projects",
                headers=_csrf(csrf, idem="bnd-59-proj"),
                json={"title": "Boundary", "target_duration_seconds": 15, "aspect_ratio": "9:16"},
            )
            assert p.status_code == 201
            pid = p.json()["id"]

            # Real wall-clock delay > 0.1s would cross xx:xx:00 if clock were unpinned.
            await asyncio.sleep(0.15)

            sh = await client.post(
                f"/api/v1/video-projects/{pid}/shots",
                headers=_csrf(csrf),
                json={"visual_prompt": "B1", "duration_seconds": 5},
            )
            assert sh.status_code == 201

            rl = await client.post(
                f"/api/v1/video-projects/{pid}/shots",
                headers=_csrf(csrf),
                json={"visual_prompt": "B2", "duration_seconds": 5},
            )
            assert rl.status_code == 429
            assert int(rl.headers["retry-after"]) == 1

            async with factory() as s:
                bind_session_tenant(s, tid)
                rows = (
                    await s.execute(
                        text(
                            "SELECT window_start, count FROM tenant_rate_limit_windows "
                            "WHERE tenant_id = :tid AND bucket_key = 'studio_write'"
                        ),
                        {"tid": tid},
                    )
                ).all()
                assert len(rows) == 1
                assert rows[0][0] == datetime(2026, 12, 29, 9, 18, 0, tzinfo=UTC)
                assert rows[0][1] == 2
    finally:
        await engine.dispose()


async def test_direct_upload_binds_to_product_serves_with_ticket_and_flows_to_project(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Rework #2: verified uploads bind into product_snapshots.images, serve via Cookie/ticket, and flow to project brief."""
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    try:
        _tid_a, _ba, _suba, sid_a, csrf_a = await _seed_and_login_tenant(
            app, factory, provider, label="binda"
        )
        _tid_b, _bb, _subb, sid_b, _csrf_b = await _seed_and_login_tenant(
            app, factory, provider, label="bindb"
        )
        png = b"\x89PNG\r\n\x1a\n" + b"\x11" * 64
        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid_a)
            init = await client.post(
                "/api/v1/uploads",
                headers=_csrf(csrf_a),
                json={
                    "filename": "mug-hero.png",
                    "content_type": "image/png",
                    "size_bytes": len(png),
                    "purpose": "product_image",
                },
            )
            assert init.status_code == 201
            info = init.json()
            uid = info["upload_id"]
            assert (
                await client.put(info["upload_url"], headers=info["required_headers"], content=png)
            ).status_code == 200
            comp = await client.post(
                f"/api/v1/uploads/{uid}/complete", headers=_csrf(csrf_a), json={}
            )
            assert comp.status_code == 200 and comp.json()["verified"] is True

            expected_ref = f"/api/v1/uploads/{uid}/file"

            # 1. Create product with verified upload -> detail & list expose image ref.
            prod = await client.post(
                "/api/v1/studio/products",
                headers=_csrf(csrf_a),
                json={"title": "Mug With Image", "upload_ids": [uid], "facts": []},
            )
            assert prod.status_code == 201
            pid = prod.json()["product_id"]
            assert prod.json()["images"] == [expected_ref]

            detail = await client.get(f"/api/v1/studio/products/{pid}")
            assert detail.status_code == 200
            assert detail.json()["images"] == [expected_ref]

            plist = await client.get("/api/v1/studio/products")
            assert plist.status_code == 200
            matched = [i for i in plist.json()["items"] if i["product_id"] == pid]
            assert matched and matched[0]["thumbnail_url"] == expected_ref

            # 2. Serve via web session cookie.
            r_file_cookie = await client.get(expected_ref)
            assert r_file_cookie.status_code == 200
            assert r_file_cookie.content == png
            assert "image/png" in r_file_cookie.headers["content-type"]

            # 3. Serve via v3 resource ticket (without session cookie).
            r_ticket = await client.post(
                "/api/v1/auth/resource-tickets",
                headers=_csrf(csrf_a),
                json={"resource_path": expected_ref},
            )
            assert r_ticket.status_code == 200
            ticket_cookies = {k: v for k, v in r_ticket.cookies.items() if k.startswith("sv_rt_")}
            assert ticket_cookies
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN
            ) as ticket_client:
                ticket_client.cookies.update(ticket_cookies)
                r_file_ticket = await ticket_client.get(expected_ref)
                assert r_file_ticket.status_code == 200
                assert r_file_ticket.content == png

            # 4. Create project from product -> brief carries product_images.
            proj = await client.post(
                "/api/v1/studio/video-projects",
                headers=_csrf(csrf_a, idem="bind-proj-from-prod"),
                json={
                    "title": "Project From Product",
                    "product_id": pid,
                    "target_duration_seconds": 15,
                    "aspect_ratio": "9:16",
                },
            )
            assert proj.status_code == 201
            proj_id = UUID(proj.json()["id"])
            async with factory() as s:
                bind_session_tenant(s, _tid_a)
                brief = await s.scalar(
                    text("SELECT brief FROM video_projects WHERE id = :pid"),
                    {"pid": proj_id},
                )
                assert brief["product_images"] == [expected_ref]

            # 5. Also verify product_media intent binds images to product & draft project.
            r_intent = await client.post(
                "/api/v1/studio/intents",
                headers=_csrf(csrf_a, idem="bind-intent-media"),
                json={
                    "intent_kind": "product_media",
                    "upload_ids": [uid],
                    "idea_text": "便携随行杯",
                    "target_duration_seconds": 15,
                    "aspect_ratio": "9:16",
                },
            )
            assert r_intent.status_code == 201
            intent_prod_id = r_intent.json()["product_id"]
            intent_proj_id = UUID(r_intent.json()["project_id"])
            intent_detail = await client.get(f"/api/v1/studio/products/{intent_prod_id}")
            assert intent_detail.status_code == 200
            assert intent_detail.json()["images"] == [expected_ref]
            async with factory() as s:
                bind_session_tenant(s, _tid_a)
                ibrief = await s.scalar(
                    text("SELECT brief FROM video_projects WHERE id = :pid"),
                    {"pid": intent_proj_id},
                )
                assert ibrief["product_images"] == [expected_ref]

            # 6. Cross-tenant access to verified upload file returns 404.
            # Clear Tenant A's sv_rt_* resource ticket cookie before switching to Tenant B's session.
            client.cookies.clear()
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid_b)
            r_other = await client.get(expected_ref)
            assert r_other.status_code == 404
    finally:
        await engine.dispose()


async def test_finalized_upload_cannot_be_overwritten_and_disk_bytes_unchanged(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Rework #3: re-PUT to verified or rejected upload returns 409 UPLOAD_ALREADY_FINALIZED without touching disk."""
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    try:
        tid, _bid, _sub, sid, csrf = await _seed_and_login_tenant(
            app, factory, provider, label="nofin"
        )
        png = b"\x89PNG\r\n\x1a\n" + b"\x22" * 64
        evil_payload = b"#EXTM3U\n#EXTINF:5.0,\nhttp://evil/seg.ts\n"
        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
            init = await client.post(
                "/api/v1/uploads",
                headers=_csrf(csrf),
                json={
                    "filename": "locked.png",
                    "content_type": "image/png",
                    "size_bytes": len(png),
                    "purpose": "product_image",
                },
            )
            assert init.status_code == 201
            info = init.json()
            uid = UUID(info["upload_id"])

            assert (
                await client.put(info["upload_url"], headers=info["required_headers"], content=png)
            ).status_code == 200
            comp = await client.post(
                f"/api/v1/uploads/{uid}/complete", headers=_csrf(csrf), json={}
            )
            assert comp.status_code == 200 and comp.json()["verified"] is True

            # Attempt overwrite with same signed headers -> 409 UPLOAD_ALREADY_FINALIZED.
            overwrite = await client.put(
                info["upload_url"], headers=info["required_headers"], content=evil_payload
            )
            assert overwrite.status_code == 409
            assert overwrite.json()["code"] == "UPLOAD_ALREADY_FINALIZED"

            # Disk bytes MUST remain original PNG and status MUST remain 'verified'.
            async with factory() as s:
                bind_session_tenant(s, tid)
                row = (
                    await s.execute(
                        text("SELECT status, object_key FROM direct_uploads WHERE id = :id"),
                        {"id": uid},
                    )
                ).one()
                assert row.status == "verified"
                assert (tmp_path / row.object_key).read_bytes() == png

            # Also verify a rejected upload cannot be overwritten (409).
            init_bad = await client.post(
                "/api/v1/uploads",
                headers=_csrf(csrf),
                json={
                    "filename": "bad.mp4",
                    "content_type": "video/mp4",
                    "size_bytes": len(evil_payload),
                    "purpose": "reference_video",
                },
            )
            assert init_bad.status_code == 201
            binfo = init_bad.json()
            assert (
                await client.put(
                    binfo["upload_url"], headers=binfo["required_headers"], content=evil_payload
                )
            ).status_code == 200
            comp_bad = await client.post(
                f"/api/v1/uploads/{binfo['upload_id']}/complete", headers=_csrf(csrf), json={}
            )
            assert comp_bad.status_code == 422
            retry_bad = await client.put(
                binfo["upload_url"], headers=binfo["required_headers"], content=evil_payload
            )
            assert retry_bad.status_code == 409
            assert retry_bad.json()["code"] == "UPLOAD_ALREADY_FINALIZED"
    finally:
        await engine.dispose()


async def test_concurrent_same_idempotency_key_returns_clean_replay_without_500(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Optional polish: concurrent duplicate Idempotency-Key serializes cleanly with zero 500."""
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    try:
        _tid, _bid, _sub, sid, csrf = await _seed_and_login_tenant(
            app, factory, provider, label="cidem"
        )
        payload = {
            "title": "Concurrent Same Key",
            "target_duration_seconds": 15,
            "aspect_ratio": "9:16",
        }

        async def _post_once() -> tuple[int, str]:
            async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as c:
                c.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
                r = await c.post(
                    "/api/v1/studio/video-projects",
                    headers=_csrf(csrf, idem="same-concurrent-key-1"),
                    json=payload,
                )
                return r.status_code, r.json()["id"]

        (st1, id1), (st2, id2) = await asyncio.gather(_post_once(), _post_once())
        assert st1 == 201 and st2 == 201
        assert id1 == id2
    finally:
        await engine.dispose()
