"""Integration tests for FU-W4-03: list_studio_video_projects batching & tenant isolation."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.tenant_guard import tenant_scope
from app.adapters.db.video_project_models import VideoProjectRecord
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.domain.identity.web_session import WEB_SESSION_COOKIE_NAME
from tests.integration.api.test_studio_b3_contracts import _login_web_client
from tests.integration.api.test_web_session_auth import HTTPS_ORIGIN
from tests.integration.conftest import SYNTHETIC_TEST_TENANT_ID


async def _seed_project_tree(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    child_count: int,
    with_ledger: bool = True,
) -> tuple[UUID, list[UUID]]:
    base_time = datetime.now(UTC) - timedelta(hours=1)
    parent_id = uuid4()
    child_ids: list[UUID] = []
    # Step with an explicit error_code to verify summary error_code parity.
    steps_json = (
        '[{"key":"strategy","label":"Strategy","status":"failed","output":{},"error_code":"PROVIDER_TIMEOUT",'
        '"error_message":"timeout","gate_after":null,"started_at":null,"finished_at":null}]'
    )
    await session.execute(
        text(
            """
            INSERT INTO video_projects (
                id, tenant_id, fact_binding_mode, selected_fact_ids, excluded_fact_ids,
                title, scene_key, status, target_duration_seconds, brief, steps,
                revision, current_step_index, execution_attempt_no, latest_stream_event_seq,
                assembly_stale, review_stale, created_at, updated_at
            ) VALUES (
                :id, :tid, 'exempt', '[]'::jsonb, '[]'::jsonb,
                'Batch Parent', 'product_direct', 'failed', 15, '{"aspect_ratio":"16:9"}'::jsonb,
                CAST(:steps AS jsonb), 1, 0, 0, 0, false, false, :ts, :ts
            )
            """
        ),
        {"id": parent_id, "tid": tenant_id, "steps": steps_json, "ts": base_time},
    )
    if with_ledger:
        await session.execute(
            text(
                """
                INSERT INTO tenant_points_accounts (tenant_id, synthetic_credit_limit, updated_at)
                VALUES (:tid, 100000, :ts)
                ON CONFLICT (tenant_id) DO NOTHING
                """
            ),
            {"tid": tenant_id, "ts": base_time},
        )
        res_id = uuid4()
        await session.execute(
            text(
                """
                INSERT INTO points_ledger_entries (
                    id, tenant_id, idempotency_key, entry_type, scope_type, project_id, reservation_id,
                    operation, provider, model, pricing_mode, price_card_version, credits,
                    estimated_cost_cny, cost_per_credit_cny, outcome, metadata, created_at
                ) VALUES (
                    :id, :tid, :ik, 'reserve', 'video_project', :pid, :rid,
                    'video', 'fake', 'fake-video', 'synthetic', 'sell-provisional-v1', 120,
                    0, 0, 'reserved', '{}'::jsonb, :ts
                )
                """
            ),
            {"id": uuid4(), "tid": tenant_id, "ik": f"res-{parent_id}", "pid": parent_id, "rid": res_id, "ts": base_time},
        )
        await session.execute(
            text(
                """
                INSERT INTO points_ledger_entries (
                    id, tenant_id, idempotency_key, entry_type, scope_type, project_id, reservation_id,
                    operation, provider, model, pricing_mode, price_card_version, credits,
                    estimated_cost_cny, cost_per_credit_cny, outcome, metadata, created_at
                ) VALUES (
                    :id, :tid, :ik, 'settle', 'video_project', :pid, :rid,
                    'video', 'fake', 'fake-video', 'synthetic', 'sell-provisional-v1', 120,
                    0, 0, 'succeeded', '{}'::jsonb, :ts
                )
                """
            ),
            {"id": uuid4(), "tid": tenant_id, "ik": f"set-{parent_id}", "pid": parent_id, "rid": res_id, "ts": base_time},
        )

    for idx in range(child_count):
        cid = uuid4()
        child_ids.append(cid)
        ts = base_time + timedelta(seconds=idx + 1)
        await session.execute(
            text(
                """
                INSERT INTO video_projects (
                    id, tenant_id, parent_project_id, derivation_kind,
                    fact_binding_mode, selected_fact_ids, excluded_fact_ids,
                    title, scene_key, status, target_duration_seconds, brief, steps,
                    revision, current_step_index, execution_attempt_no, latest_stream_event_seq,
                    assembly_stale, review_stale, created_at, updated_at
                ) VALUES (
                    :id, :tid, :pid, 'aspect_ratio',
                    'exempt', '[]'::jsonb, '[]'::jsonb,
                    :title, 'product_direct', 'draft', 15, '{"aspect_ratio":"9:16"}'::jsonb, '[]'::jsonb,
                    1, 0, 0, 0, false, false, :ts, :ts
                )
                """
            ),
            {"id": cid, "tid": tenant_id, "pid": parent_id, "title": f"Child {idx}", "ts": ts},
        )
        if with_ledger:
            res_id = uuid4()
            credits = 10 + (idx % 5)
            await session.execute(
                text(
                    """
                    INSERT INTO points_ledger_entries (
                        id, tenant_id, idempotency_key, entry_type, scope_type, project_id, reservation_id,
                        operation, provider, model, pricing_mode, price_card_version, credits,
                        estimated_cost_cny, cost_per_credit_cny, outcome, metadata, created_at
                    ) VALUES (
                        :id, :tid, :ik, 'reserve', 'video_project', :pid, :rid,
                        'video', 'fake', 'fake-video', 'synthetic', 'sell-provisional-v1', :cr,
                        0, 0, 'reserved', '{}'::jsonb, :ts
                    )
                    """
                ),
                {"id": uuid4(), "tid": tenant_id, "ik": f"res-{cid}", "pid": cid, "rid": res_id, "cr": credits, "ts": ts},
            )
            await session.execute(
                text(
                    """
                    INSERT INTO points_ledger_entries (
                        id, tenant_id, idempotency_key, entry_type, scope_type, project_id, reservation_id,
                        operation, provider, model, pricing_mode, price_card_version, credits,
                        estimated_cost_cny, cost_per_credit_cny, outcome, metadata, created_at
                    ) VALUES (
                        :id, :tid, :ik, 'settle', 'video_project', :pid, :rid,
                        'video', 'fake', 'fake-video', 'synthetic', 'sell-provisional-v1', :cr,
                        0, 0, 'succeeded', '{}'::jsonb, :ts
                    )
                    """
                ),
                {"id": uuid4(), "tid": tenant_id, "ik": f"set-{cid}", "pid": cid, "rid": res_id, "cr": credits, "ts": ts},
            )
    await session.flush()
    return parent_id, child_ids


async def _measure_list_sql_and_latency(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    *,
    child_count: int,
    tenant_id: UUID,
    billing_account_id: UUID,
    user_id: str,
    sub: str,
    email: str,
) -> tuple[int, float, dict[str, object]]:
    app, _provider, sid, _csrf = await _login_web_client(
        db_session,
        monkeypatch,
        tenant_id=tenant_id,
        billing_account_id=billing_account_id,
        user_id=user_id,
        sub=sub,
        email=email,
    )
    factory = async_sessionmaker(
        bind=db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    async with factory() as s:
        parent_id, child_ids = await _seed_project_tree(
            s,
            tenant_id=tenant_id,
            child_count=child_count,
        )
        await s.commit()

    sync_conn = db_session.bind.sync_connection if hasattr(db_session.bind, "sync_connection") else db_session.bind.sync_engine
    sql_statements: list[str] = []

    def _count_sql(_conn: object, _cursor: object, statement: str, *_args: object) -> None:
        sql_statements.append(statement)

    event.listen(sync_conn, "before_cursor_execute", _count_sql)
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url=HTTPS_ORIGIN,
            cookies={WEB_SESSION_COOKIE_NAME: sid},
        ) as client:
            t0 = time.monotonic()
            resp = await client.get(
                "/api/v1/studio/video-projects",
                params={"limit": 100},
            )
            elapsed_ms = (time.monotonic() - t0) * 1000.0
    finally:
        event.remove(sync_conn, "before_cursor_execute", _count_sql)

    assert resp.status_code == 200
    body = resp.json()
    assert len(body["items"]) == 1 + child_count
    by_id = {item["id"]: item for item in body["items"]}
    parent_item = by_id[str(parent_id)]
    assert parent_item["error_code"] == "PROVIDER_TIMEOUT"
    assert parent_item["credits_used"] == 120
    assert parent_item["aspect_ratio"] == "16:9"
    assert parent_item["parent_project_id"] is None
    assert parent_item["derivation_kind"] is None
    for idx, cid in enumerate(child_ids):
        c_item = by_id[str(cid)]
        assert c_item["parent_project_id"] == str(parent_id)
        assert c_item["derivation_kind"] == "aspect_ratio"
        assert c_item["credits_used"] == 10 + (idx % 5)
        assert c_item["error_code"] is None
    return len(sql_statements), elapsed_ms, body


async def test_project_list_sql_count_is_constant_for_0_10_50_children(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    counts: dict[int, int] = {}
    timings: dict[int, float] = {}
    for n_children in (0, 10, 50):
        tid = uuid4()
        bid = uuid4()
        sql_count, ms, _body = await _measure_list_sql_and_latency(
            db_session,
            monkeypatch,
            child_count=n_children,
            tenant_id=tid,
            billing_account_id=bid,
            user_id=f"usr-n1-{n_children}-{tid.hex[:6]}",
            sub=f"sub-n1-{n_children}-{tid.hex[:6]}",
            email=f"n1-{n_children}@example.test",
        )
        counts[n_children] = sql_count
        timings[n_children] = round(ms, 2)

    assert counts[0] == counts[10] == counts[50], (
        f"Expected constant SQL count regardless of child count, got counts={counts} timings_ms={timings}"
    )


async def test_batch_repositories_enforce_strict_tenant_isolation(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_b = UUID("22222222-2222-4222-8222-222222222222")
    factory = async_sessionmaker(
        bind=db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    async with factory() as s:
        await s.execute(
            text(
                """
                INSERT INTO tenants (id, kind, name, status)
                VALUES (:tid, 'organization', 'Tenant B Isolation', 'active')
                ON CONFLICT (id) DO NOTHING
                """
            ),
            {"tid": tenant_b},
        )
        parent_a, _ = await _seed_project_tree(s, tenant_id=SYNTHETIC_TEST_TENANT_ID, child_count=1)
        parent_b, _ = await _seed_project_tree(s, tenant_id=tenant_b, child_count=1)
        rec_a = await s.get(VideoProjectRecord, parent_a)
        rec_b = await s.get(VideoProjectRecord, parent_b)
        await s.commit()

    assert rec_a is not None and rec_b is not None

    with tenant_scope(SYNTHETIC_TEST_TENANT_ID):
        async with factory() as s:
            repo_a = VideoProjectRepository(s, tenant_id=SYNTHETIC_TEST_TENANT_ID)
            ledger_a = PointsLedgerRepository(s, tenant_id=SYNTHETIC_TEST_TENANT_ID)
            hydrated = await repo_a.hydrate_many([rec_a, rec_b])
            assert [p.id for p in hydrated] == [parent_a]
            settled = await ledger_a.get_settled_credits_by_project_ids([parent_a, parent_b])
            assert settled == {parent_a: 120}
            assert parent_b not in settled

    # HTTP list endpoint must never leak Tenant B's projects.
    app, _provider, sid, _csrf = await _login_web_client(db_session, monkeypatch)
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url=HTTPS_ORIGIN,
        cookies={WEB_SESSION_COOKIE_NAME: sid},
    ) as client:
        resp = await client.get(
            "/api/v1/studio/video-projects",
            params={"limit": 100},
        )
    assert resp.status_code == 200
    returned_ids = {item["id"] for item in resp.json()["items"]}
    assert str(parent_a) in returned_ids
    assert str(parent_b) not in returned_ids
