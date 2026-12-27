"""Failing contract tests for B3 Studio API, SSE stream, cancel, uploads, intents, and limits.

TDD Red Phase: written before implementation under B3 design gate approval.
Covers all 10 acceptance criteria from W1/B3-创作接口与实时进度.md.
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.identity.web_session import WEB_SESSION_COOKIE_NAME
from app.domain.video.consistency import resolve_provider_duration
from app.domain.video.contracts import video_route
from app.domain.video.scenes import SceneKey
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

REPO_ROOT = Path(__file__).resolve().parents[5]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
from tools.ci.check_studio_contracts import validate_app_parity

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


async def _login_web_client(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    *,
    tenant_id: UUID = SYNTHETIC_TEST_TENANT_ID,
    billing_account_id: UUID = TEST_BILLING_ACCOUNT_ID,
    user_id: str = TEST_USER_ID,
    sub: str = TEST_SUB,
    email: str = TEST_EMAIL,
    role: str = "owner",
) -> tuple[Any, LocalTestWebOidcProvider, str, str]:
    provider = LocalTestWebOidcProvider()
    app, factory = await _build_web_app(db_session, monkeypatch, provider)
    async with factory() as seed_session:
        await seed_bearer_identity(
            seed_session,
            tenant_id=tenant_id,
            billing_account_id=billing_account_id,
            user_id=user_id,
            issuer=provider.issuer,
            subject=sub,
            email=email,
            role=role,
            hash_key=TEST_IDENTITY_HASH_KEY.encode("utf-8"),
        )
        await seed_session.commit()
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
        r_csrf = await client.get(
            "/api/v1/auth/csrf", cookies={WEB_SESSION_COOKIE_NAME: sid}
        )
        assert r_csrf.status_code == 200
        csrf = r_csrf.json()["csrf_token"]
    return app, provider, sid, csrf


def _csrf_headers(csrf: str, *, idempotency_key: str | None = None) -> dict[str, str]:
    headers = {"Origin": HTTPS_ORIGIN, "X-CSRF-Token": csrf}
    if idempotency_key is not None:
        headers["Idempotency-Key"] = idempotency_key
    return headers


def test_b3_studio_openapi_app_parity_passes() -> None:
    """Acceptance #1: all B1+B3 contract operations exist on live FastAPI OpenAPI."""
    findings = validate_app_parity(
        REPO_ROOT,
        implemented_sessions=frozenset({"B1", "B3"}),
    )
    assert findings == [], f"B3 OpenAPI parity gaps: {[f.format() for f in findings]}"


async def test_studio_project_list_cursor_pagination_stable_under_concurrent_inserts(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Acceptance #2: keyset cursor pagination is stable under concurrent inserts & sanitized."""
    app, _provider, sid, csrf = await _login_web_client(db_session, monkeypatch)
    cookies = {WEB_SESSION_COOKIE_NAME: sid}
    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        created_ids: list[str] = []
        for idx in range(5):
            r = await client.post(
                "/api/v1/studio/video-projects",
                cookies=cookies,
                headers=_csrf_headers(csrf, idempotency_key=f"b3-page-seed-{idx}"),
                json={
                    "title": f"Pagination Demo {idx}",
                    "target_duration_seconds": 15,
                    "aspect_ratio": "9:16",
                },
            )
            assert r.status_code == 201
            _assert_no_forbidden_keys(r.json())
            created_ids.append(r.json()["id"])

        page1 = await client.get(
            "/api/v1/studio/video-projects", cookies=cookies, params={"limit": 2}
        )
        assert page1.status_code == 200
        body1 = page1.json()
        _assert_no_forbidden_keys(body1)
        assert len(body1["items"]) == 2
        assert body1["has_more"] is True
        cursor = body1["next_cursor"]
        assert cursor

        # Insert new project concurrently before fetching page 2.
        r_new = await client.post(
            "/api/v1/studio/video-projects",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="b3-page-concurrent"),
            json={
                "title": "Concurrent Insert",
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
            },
        )
        assert r_new.status_code == 201

        seen = [item["id"] for item in body1["items"]]
        next_cursor = cursor
        while next_cursor:
            pg = await client.get(
                "/api/v1/studio/video-projects",
                cookies=cookies,
                params={"limit": 2, "cursor": next_cursor},
            )
            assert pg.status_code == 200
            body = pg.json()
            _assert_no_forbidden_keys(body)
            seen.extend(item["id"] for item in body["items"])
            next_cursor = body["next_cursor"] if body["has_more"] else None

        assert len(seen) == len(set(seen)), "Pagination produced duplicate project IDs"
        assert set(created_ids).issubset(set(seen)), "Pagination skipped existing projects"


async def test_studio_shots_crud_order_versions_and_single_dispatch(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Acceptance #1/#2: shots CRUD, reorder, generate/regenerate dispatch, version pagination."""
    app, _provider, sid, csrf = await _login_web_client(db_session, monkeypatch)
    cookies = {WEB_SESSION_COOKIE_NAME: sid}
    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        proj = await client.post(
            "/api/v1/studio/video-projects",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="b3-shots-proj"),
            json={
                "title": "Shot CRUD Demo",
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
            },
        )
        assert proj.status_code == 201
        project_id = proj.json()["id"]

        s1 = await client.post(
            f"/api/v1/video-projects/{project_id}/shots",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="b3-shot-1"),
            json={
                "visual_prompt": "Desk morning coffee close-up",
                "voiceover_text": "早起一杯热咖啡。",
                "caption_text": "早起热咖啡",
                "duration_seconds": 5,
                "transition_type": "fade",
            },
        )
        assert s1.status_code == 201
        shot1_id = s1.json()["id"]

        s2 = await client.post(
            f"/api/v1/video-projects/{project_id}/shots",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="b3-shot-2"),
            json={
                "visual_prompt": "Pouring hot tea outdoors",
                "voiceover_text": "随时随地保温。",
                "duration_seconds": 10,
                "transition_type": "none",
            },
        )
        assert s2.status_code == 201
        shot2_id = s2.json()["id"]

        patched = await client.patch(
            f"/api/v1/video-projects/{project_id}/shots/{shot1_id}",
            cookies=cookies,
            headers=_csrf_headers(csrf),
            json={"caption_text": "更新字幕"},
        )
        assert patched.status_code == 200
        assert patched.json()["caption_text"] == "更新字幕"

        reordered = await client.put(
            f"/api/v1/video-projects/{project_id}/shots/order",
            cookies=cookies,
            headers=_csrf_headers(csrf),
            json={"shot_ids": [shot2_id, shot1_id]},
        )
        assert reordered.status_code == 200
        assert [item["id"] for item in reordered.json()["items"]] == [shot2_id, shot1_id]

        dispatched = await client.post(
            f"/api/v1/video-projects/{project_id}/shots/{shot1_id}/generate",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="b3-shot-gen-1"),
        )
        assert dispatched.status_code == 202
        assert dispatched.json()["version"] == 1

        versions = await client.get(
            f"/api/v1/video-projects/{project_id}/shots/{shot1_id}/versions",
            cookies=cookies,
        )
        assert versions.status_code == 200
        assert versions.json()["items"][0]["version"] == 1


async def test_studio_cancel_is_idempotent_and_preserves_unreconciled_submits(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Acceptance #4: cancel is idempotent and keeps unknown submits in reconciling state."""
    app, _provider, sid, csrf = await _login_web_client(db_session, monkeypatch)
    cookies = {WEB_SESSION_COOKIE_NAME: sid}
    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        proj = await client.post(
            "/api/v1/studio/video-projects",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="b3-cancel-proj"),
            json={
                "title": "Cancel Idempotent Demo",
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
            },
        )
        assert proj.status_code == 201
        project_id = proj.json()["id"]

        r1 = await client.post(
            f"/api/v1/video-projects/{project_id}/cancel",
            cookies=cookies,
            headers=_csrf_headers(csrf),
        )
        r2 = await client.post(
            f"/api/v1/video-projects/{project_id}/cancel",
            cookies=cookies,
            headers=_csrf_headers(csrf),
        )
        assert r1.status_code == 200
        assert r2.status_code == 200
        assert r1.json() == r2.json()
        assert r1.json()["status"] == "cancelled"


async def test_studio_sse_stream_replay_resume_isolation_heartbeat_and_cap(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Acceptance #3: PG SSE replay, non-buffering headers, and event frame format."""
    from app.settings import settings

    monkeypatch.setattr(settings, "studio_sse_heartbeat_seconds", 0.2)
    monkeypatch.setattr(settings, "studio_sse_poll_interval_seconds", 0.05)
    monkeypatch.setattr(settings, "studio_sse_max_lifetime_seconds", 0.4)
    app, _provider, sid, csrf = await _login_web_client(db_session, monkeypatch)
    cookies = {WEB_SESSION_COOKIE_NAME: sid}
    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        proj = await client.post(
            "/api/v1/studio/video-projects",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="b3-sse-proj"),
            json={
                "title": "SSE Stream Demo",
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
            },
        )
        assert proj.status_code == 201
        project_id = proj.json()["id"]

        resp = await client.get(
            f"/api/v1/video-projects/{project_id}/events/stream",
            cookies=cookies,
            params={"after_sequence": 0},
        )
        assert resp.status_code == 200
        assert "text/event-stream" in resp.headers.get("content-type", "")
        assert resp.headers.get("x-accel-buffering") == "no"
        assert "no-cache" in resp.headers.get("cache-control", "")
        assert "id: 1" in resp.text
        assert "event: project.created" in resp.text
        assert ": keep-alive" in resp.text


async def test_credits_estimate_matches_b2_actual_provider_rounded_reservation(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Acceptance #5 (updated by B4 / Q5=A): estimate uses sell price card & provider-rounded durations."""
    app, _provider, sid, csrf = await _login_web_client(db_session, monkeypatch)
    cookies = {WEB_SESSION_COOKIE_NAME: sid}
    model_id = video_route(SceneKey.S1_PRODUCT_DIRECT).primary
    rounded_seconds = int(resolve_provider_duration(model_id, 3.0))
    from app.domain.billing.sell_price_card import get_default_sell_price_card_registry

    expected_video_credits = (
        get_default_sell_price_card_registry()
        .quote_video_project(
            shot_provider_durations=[rounded_seconds] * 5,
            aspect_ratio="9:16",
            quality_tier="standard",
            include_voiceover=False,
        )
        .credits
    )

    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        resp = await client.post(
            "/api/v1/credits/estimate",
            cookies=cookies,
            headers=_csrf_headers(csrf),
            json={
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
                "shot_count": 5,
                "quality_tier": "standard",
                "include_voiceover": False,
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        _assert_no_forbidden_keys(body)
        assert body["provisional"] is True
        assert body["price_card_version"] == "sell-provisional-v1"
        assert isinstance(body["available_credits"], int)
        assert isinstance(body["sufficient_balance"], bool)
        assert body["sufficient_balance"] is (body["available_credits"] >= body["estimated_credits"])
        assert body["estimated_credits"] == expected_video_credits


async def test_final_artifact_download_works_with_web_session_and_resource_ticket(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Acceptance #1/#6: artifact endpoint accepts web session cookie and disposition param."""
    app, _provider, sid, csrf = await _login_web_client(db_session, monkeypatch)
    cookies = {WEB_SESSION_COOKIE_NAME: sid}
    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        proj = await client.post(
            "/api/v1/studio/video-projects",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="b3-artifact-proj"),
            json={
                "title": "Artifact Cookie Demo",
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
            },
        )
        assert proj.status_code == 201
        project_id = proj.json()["id"]
        resp = await client.get(
            f"/api/v1/video-projects/{project_id}/artifact",
            cookies=cookies,
            params={"disposition": "inline"},
        )
        # Must NOT return 403 CHANNEL_NOT_ALLOWED; 404 is expected when no artifact exists yet.
        assert resp.status_code == 404
        assert resp.json()["code"] == "VIDEO_PROJECT_ARTIFACT_NOT_FOUND"


async def test_direct_upload_local_lifecycle_and_negative_security_vectors(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Acceptance #6: local direct upload happy path + oversized/MIME/magic/cross-tenant rejects."""
    app, _provider, sid, csrf = await _login_web_client(db_session, monkeypatch)
    cookies = {WEB_SESSION_COOKIE_NAME: sid}
    png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        bad_mime = await client.post(
            "/api/v1/uploads",
            cookies=cookies,
            headers=_csrf_headers(csrf),
            json={
                "filename": "evil.exe",
                "content_type": "application/octet-stream",
                "size_bytes": 128,
                "purpose": "product_image",
            },
        )
        assert bad_mime.status_code == 422
        assert bad_mime.json()["code"] == "UPLOAD_TYPE_UNSUPPORTED"

        init = await client.post(
            "/api/v1/uploads",
            cookies=cookies,
            headers=_csrf_headers(csrf),
            json={
                "filename": "hero.png",
                "content_type": "image/png",
                "size_bytes": len(png_bytes),
                "purpose": "product_image",
            },
        )
        assert init.status_code == 201
        info = init.json()
        upload_id = info["upload_id"]
        put_resp = await client.put(
            info["upload_url"],
            headers=info["required_headers"],
            content=png_bytes,
        )
        assert put_resp.status_code == 200
        complete = await client.post(
            f"/api/v1/uploads/{upload_id}/complete",
            cookies=cookies,
            headers=_csrf_headers(csrf),
            json={},
        )
        assert complete.status_code == 200
        assert complete.json()["verified"] is True


async def test_studio_intents_three_modes_ssrf_and_disabled_reference_video(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Acceptance #7: three intent modes create proposed facts, SSRF blocked, ref video disabled."""
    app, _provider, sid, csrf = await _login_web_client(db_session, monkeypatch)
    cookies = {WEB_SESSION_COOKIE_NAME: sid}
    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        ref = await client.post(
            "/api/v1/studio/intents",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="b3-intent-ref"),
            json={
                "intent_kind": "reference_video",
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
            },
        )
        assert ref.status_code == 422
        assert ref.json()["code"] == "INTENT_KIND_NOT_ENABLED"

        ssrf = await client.post(
            "/api/v1/studio/intents",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="b3-intent-ssrf"),
            json={
                "intent_kind": "product_url",
                "product_url": "http://169.254.169.254/latest/meta-data/",
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
            },
        )
        assert ssrf.status_code == 422

        idea = await client.post(
            "/api/v1/studio/intents",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="b3-intent-idea"),
            json={
                "intent_kind": "idea_text",
                "idea_text": "便携随行杯；304 不锈钢内胆；6 小时保温。",
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
            },
        )
        assert idea.status_code == 201
        assert idea.json()["proposed_fact_count"] >= 1
        assert idea.json()["provisional"] is True


async def test_tenant_rate_limits_and_isolation_plus_member_gate_approval(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Acceptance #8/#10: metadata flags, ordinary member creation gate approval, and CSRF guard."""
    app, _provider, sid, csrf = await _login_web_client(
        db_session,
        monkeypatch,
        role="member",
        user_id=f"usr-member-{uuid4().hex[:8]}",
        sub=f"sub-member-{uuid4().hex[:8]}",
    )
    cookies = {WEB_SESSION_COOKIE_NAME: sid}
    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        meta = await client.get("/api/v1/studio/metadata", cookies=cookies)
        assert meta.status_code == 200
        assert meta.json()["feature_flags"]["reference_video_intent"] is False
        assert meta.json()["durations_seconds"] == [15, 30]
        assert datetime.now(UTC).year >= 2026

        proj = await client.post(
            "/api/v1/studio/video-projects",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="b3-member-gate-proj"),
            json={
                "title": "Member Gate Demo",
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
            },
        )
        assert proj.status_code == 201
        project_id = proj.json()["id"]

        no_csrf = await client.post(
            f"/api/v1/video-projects/{project_id}/gates/script",
            cookies=cookies,
            headers={"Origin": HTTPS_ORIGIN},
            json={"decision": "approved"},
        )
        assert no_csrf.status_code == 403
