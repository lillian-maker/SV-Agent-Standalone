"""TDD tests for W4-FIX2 item 6: B9 error code registry and optional Idempotency-Key on create_project_shot."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text

from app.adapters.db.avatar_dubbing_models import ProductFactTranslationRecord
from app.adapters.db.tenant_guard import tenant_scope
from app.domain.identity.web_session import WEB_SESSION_COOKIE_NAME
from app.domain.sage_contracts.error_codes import ERROR_CODE_MAPPINGS
from app.settings import settings
from tests.integration.api.test_studio_b3_features import (
    HTTPS_ORIGIN,
    _csrf,
    _seed_and_login_tenant,
    _setup_committed_app,
)


def test_b9_error_codes_registry_status_and_seller_messages() -> None:
    assert ERROR_CODE_MAPPINGS["AVATAR_DUBBING_NOT_ENABLED"].default_http_status == 404

    not_found = ERROR_CODE_MAPPINGS.get("FACT_TRANSLATION_NOT_FOUND")
    assert not_found is not None
    assert not_found.default_http_status == 404
    assert any("\u4e00" <= ch <= "\u9fff" for ch in not_found.seller_message)

    empty = ERROR_CODE_MAPPINGS.get("FACT_TRANSLATION_EMPTY")
    assert empty is not None
    assert empty.default_http_status == 422
    assert any("\u4e00" <= ch <= "\u9fff" for ch in empty.seller_message)


async def test_confirm_fact_translation_prohibited_text_returns_translation_market_prohibited(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    monkeypatch.setattr(settings, "studio_feature_avatar_dubbing", True)
    try:
        tid, _bid, _sub, sid, csrf = await _seed_and_login_tenant(
            app, factory, provider, label="w4f2ec6"
        )
        now = datetime.now(UTC)
        prod_id = uuid4()
        snap_id = uuid4()
        fact_id = uuid4()
        tr_id = uuid4()
        with tenant_scope(tid):
            async with factory() as s, s.begin():
                await s.execute(
                    text(
                        "INSERT INTO product_sources (id, tenant_id, source_type, retrieved_at, "
                        "content_digest, raw_payload, parse_status) "
                        "VALUES (:id, :tid, 'manual', :now, :dig, '{}'::jsonb, 'parsed')"
                    ),
                    {"id": prod_id, "tid": tid, "now": now, "dig": "a" * 64},
                )
                await s.execute(
                    text(
                        "INSERT INTO product_snapshots (id, source_id, title, category_path, images, "
                        "canonical_digest, created_at) "
                        "VALUES (:id, :pid, 'Cream', '[]'::jsonb, '[]'::jsonb, :dig, :now)"
                    ),
                    {"id": snap_id, "pid": prod_id, "dig": "b" * 64, "now": now},
                )
                await s.execute(
                    text(
                        "INSERT INTO product_facts "
                        "(id, snapshot_id, claim_type, claim, value, evidence_kind, "
                        "evidence_locator, evidence_excerpt, confidence, status, updated_at) "
                        "VALUES (:id, :snap, 'benefit', '温和舒适，适合敏感肌', '{}'::jsonb, "
                        "'user_assertion', 'manual', '温和舒适，适合敏感肌', 1.0000, 'confirmed', :now)"
                    ),
                    {"id": fact_id, "snap": snap_id, "now": now},
                )
                s.add(
                    ProductFactTranslationRecord(
                        id=tr_id,
                        fact_id=fact_id,
                        snapshot_id=snap_id,
                        locale="en-US",
                        version=1,
                        source_claim_sha256="c" * 64,
                        translated_claim="Gentle comfort for sensitive skin",
                        status="proposed",
                        origin="machine_draft",
                        translated_by="provider:fake",
                        confirmed_by=None,
                        confirmed_at=None,
                        created_at=now,
                    )
                )

        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
            resp = await client.post(
                f"/api/v1/products/{prod_id}/fact-translations/{tr_id}/confirm",
                headers=_csrf(csrf, idem=f"cf-{uuid4().hex}"),
                json={
                    "decision": "confirm",
                    "translated_claim": "FDA approved miracle cure",
                    "target_region": "US",
                },
            )
            assert resp.status_code == 422, resp.text
            assert resp.json()["code"] == "TRANSLATION_MARKET_PROHIBITED"

        with tenant_scope(tid):
            async with factory() as s:
                rows = list(
                    (
                        await s.scalars(
                            select(ProductFactTranslationRecord).where(
                                ProductFactTranslationRecord.fact_id == fact_id
                            )
                        )
                    ).all()
                )
        assert len(rows) == 1
    finally:
        await engine.dispose()


async def test_create_project_shot_optional_idempotency_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    try:
        _tid, _bid, _sub, sid, csrf = await _seed_and_login_tenant(
            app, factory, provider, label="w4f2sid"
        )
        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
            r_p = await client.post(
                "/api/v1/studio/video-projects",
                headers=_csrf(csrf, idem=f"p-{uuid4().hex}"),
                json={
                    "title": "Shot Idempotency Project",
                    "target_duration_seconds": 15,
                    "aspect_ratio": "9:16",
                    "fast_mode": True,
                },
            )
            assert r_p.status_code == 201, r_p.text
            pid = UUID(r_p.json()["id"])

            # 1. Without Idempotency-Key: creates two distinct shots normally.
            r1 = await client.post(
                f"/api/v1/video-projects/{pid}/shots",
                headers=_csrf(csrf),
                json={"visual_prompt": "No idem shot", "duration_seconds": 3},
            )
            r2 = await client.post(
                f"/api/v1/video-projects/{pid}/shots",
                headers=_csrf(csrf),
                json={"visual_prompt": "No idem shot", "duration_seconds": 3},
            )
            assert r1.status_code == 201, r1.text
            assert r2.status_code == 201, r2.text
            assert r1.json()["id"] != r2.json()["id"]

            # 2. With Idempotency-Key: same key + same body returns cached 201 (no duplicate).
            idem_key = f"shot-idem-{uuid4().hex}"
            body = {"visual_prompt": "Idem shot A", "duration_seconds": 4}
            r3 = await client.post(
                f"/api/v1/video-projects/{pid}/shots",
                headers=_csrf(csrf, idem=idem_key),
                json=body,
            )
            r4 = await client.post(
                f"/api/v1/video-projects/{pid}/shots",
                headers=_csrf(csrf, idem=idem_key),
                json=body,
            )
            assert r3.status_code == 201, r3.text
            assert r4.status_code == 201, r4.text
            assert r3.json()["id"] == r4.json()["id"]

            # 3. Same key + different body returns 409 IDEMPOTENCY_CONFLICT.
            r5 = await client.post(
                f"/api/v1/video-projects/{pid}/shots",
                headers=_csrf(csrf, idem=idem_key),
                json={"visual_prompt": "Different body", "duration_seconds": 4},
            )
            assert r5.status_code == 409, r5.text
            assert r5.json()["code"] == "IDEMPOTENCY_CONFLICT"

            # Verify exactly 3 shots exist on the project (not 4).
            r_list = await client.get(f"/api/v1/video-projects/{pid}/shots")
            assert r_list.status_code == 200
            assert len(r_list.json()["items"]) == 3
    finally:
        await engine.dispose()
