"""Integration & concurrency tests for PostgreSQL-backed MCP idempotency (CF-01)."""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.adapters.db.mcp_idempotency_models import McpIdempotencyRecord
from app.adapters.db.mcp_idempotency_repository import McpIdempotencyRepository
from app.adapters.db.tenant_guard import tenant_scope
from app.adapters.mcp import McpEdgeStore, McpPrincipal, McpService
from app.domain.common.safe_projection import UnsafeProjectionValueError
from app.settings import settings


def _rpc_call(tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": tool_name, "arguments": arguments},
    }


async def _ensure_tenant(session: AsyncSession, tenant_id: UUID, name: str) -> None:
    await session.execute(
        text(
            "INSERT INTO tenants (id, kind, name, status) "
            "VALUES (:id, 'personal', :name, 'active')"
        ),
        {"id": tenant_id, "name": name},
    )


async def _create_quote(
    service: McpService,
    principal: McpPrincipal,
    workflow: str = "video-quality-review",
) -> str:
    res, st = await service.handle_request(
        _rpc_call("sage_quote", {"workflow": workflow, "inputs": {"project_id": "proj-1"}}),
        principal=principal,
    )
    assert st == 200
    return str(res["result"]["structuredContent"]["quote_id"])


async def test_pg_idempotency_cross_restart_conflict_pending_ttl_and_isolation(
    db_session: AsyncSession,
) -> None:
    tenant_a = uuid4()
    tenant_b = uuid4()
    idem_key = f"idem-pg-{uuid4().hex[:10]}"
    now = datetime(2026, 12, 26, 12, 0, 0, tzinfo=UTC)

    await _ensure_tenant(db_session, tenant_a, "CF01 Tenant A")
    await _ensure_tenant(db_session, tenant_b, "CF01 Tenant B")
    await db_session.flush()

    p_a = McpPrincipal(actor_id="actor-a", tenant_id=tenant_a, scopes=frozenset({"store.mcp"}))
    p_b = McpPrincipal(actor_id="actor-b", tenant_id=tenant_b, scopes=frozenset({"store.mcp"}))

    store_1 = McpEdgeStore(clock=lambda: now)
    svc_1 = McpService(store_1, settings)
    q1 = await _create_quote(svc_1, p_a)
    q2 = await _create_quote(svc_1, p_a, workflow="script-fact-validation")

    with tenant_scope(tenant_a):
        r1_res, r1_st = await svc_1.handle_request(
            _rpc_call("sage_run", {"quote_id": q1, "idempotency_key": idem_key}),
            principal=p_a,
            session=db_session,
        )
    assert r1_st == 200
    run_id = r1_res["result"]["structuredContent"]["run_id"]
    assert r1_res["result"]["structuredContent"]["idempotent_replay"] is False
    await db_session.flush()

    # Simulate process restart: brand-new empty McpEdgeStore with zero in-memory runs/quotes.
    store_2 = McpEdgeStore(clock=lambda: now)
    svc_2 = McpService(store_2, settings)
    with tenant_scope(tenant_a):
        replay_res, replay_st = await svc_2.handle_request(
            _rpc_call("sage_run", {"quote_id": q1, "idempotency_key": idem_key}),
            principal=p_a,
            session=db_session,
        )
    assert replay_st == 200
    assert replay_res["result"]["structuredContent"]["run_id"] == run_id
    assert replay_res["result"]["structuredContent"]["idempotent_replay"] is True

    # Mismatched quote_id -> 409 IDEMPOTENCY_CONFLICT
    with tenant_scope(tenant_a):
        conflict_res, conflict_st = await svc_2.handle_request(
            _rpc_call("sage_run", {"quote_id": q2, "idempotency_key": idem_key}),
            principal=p_a,
            session=db_session,
        )
    assert conflict_st == 409
    assert conflict_res["error"]["data"]["sage_code"] == "IDEMPOTENCY_CONFLICT"

    # Cross-tenant isolation: Tenant B can use the exact same idempotency_key independently.
    q_b = await _create_quote(svc_2, p_b)
    with tenant_scope(tenant_b):
        rb_res, rb_st = await svc_2.handle_request(
            _rpc_call("sage_run", {"quote_id": q_b, "idempotency_key": idem_key}),
            principal=p_b,
            session=db_session,
        )
    assert rb_st == 200
    assert rb_res["result"]["structuredContent"]["run_id"] != run_id
    assert rb_res["result"]["structuredContent"]["idempotent_replay"] is False

    # Pending in-flight placeholder -> 409 IDEMPOTENCY_CONFLICT, never calls create_run.
    pending_key = f"idem-pending-{uuid4().hex[:10]}"
    q_pending = await _create_quote(svc_2, p_a)
    repo = McpIdempotencyRepository()
    with tenant_scope(tenant_a):
        claimed_id = await repo.try_claim(
            db_session,
            tenant_id=tenant_a,
            idempotency_key=pending_key,
            quote_id=q_pending,
            now=now,
            expires_at=now + timedelta(hours=24),
        )
        assert claimed_id is not None
        await db_session.flush()
        pending_res, pending_st = await svc_2.handle_request(
            _rpc_call("sage_run", {"quote_id": q_pending, "idempotency_key": pending_key}),
            principal=p_a,
            session=db_session,
        )
    assert pending_st == 409
    assert pending_res["error"]["data"]["sage_code"] == "IDEMPOTENCY_CONFLICT"

    # Sensitive payload screening on mark_completed rejects presigned URLs & absolute paths.
    for bad_payload in (
        {"url": "https://cos.example.com/v.mp4?q-signature=secret123"},
        {"path": "/Users/alice/private/secret.mp4"},
    ):
        with tenant_scope(tenant_a), pytest.raises(UnsafeProjectionValueError):
            await repo.mark_completed(
                db_session,
                tenant_id=tenant_a,
                record_id=claimed_id,
                run_id="run-bad",
                response_payload=bad_payload,
                now=now,
            )

    # After 24h TTL expires, same key creates a brand-new run.
    now = now + timedelta(hours=24, seconds=1)
    q_after = await _create_quote(svc_1, p_a)
    with tenant_scope(tenant_a):
        new_res, new_st = await svc_1.handle_request(
            _rpc_call("sage_run", {"quote_id": q_after, "idempotency_key": idem_key}),
            principal=p_a,
            session=db_session,
        )
    assert new_st == 200
    assert new_res["result"]["structuredContent"]["run_id"] != run_id
    assert new_res["result"]["structuredContent"]["idempotent_replay"] is False


async def test_pg_idempotency_two_concurrent_requests_create_single_run() -> None:
    conc_url = os.environ.get("SV_CONCURRENCY_TEST_DATABASE_URL")
    assert conc_url, "SV_CONCURRENCY_TEST_DATABASE_URL must be configured"

    engine = create_async_engine(conc_url, pool_pre_ping=True)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    tenant_id = uuid4()
    idem_key = f"idem-conc-{uuid4().hex[:12]}"
    now = datetime(2026, 12, 26, 12, 0, 0, tzinfo=UTC)

    class _CountingStore(McpEdgeStore):
        def __init__(self) -> None:
            super().__init__(clock=lambda: now)
            self.create_run_calls = 0

        def create_run(self, **kwargs: Any) -> Any:
            self.create_run_calls += 1
            return super().create_run(**kwargs)

    try:
        async with factory() as seed_session, seed_session.begin():
            await _ensure_tenant(seed_session, tenant_id, "CF01 Concurrency Tenant")

        shared_store = _CountingStore()
        principal = McpPrincipal(
            actor_id="actor-conc",
            tenant_id=tenant_id,
            scopes=frozenset({"store.mcp"}),
        )
        service = McpService(shared_store, settings)
        quote_id = await _create_quote(service, principal)
        barrier = asyncio.Barrier(2)

        async def _worker() -> tuple[dict[str, Any], int]:
            async with factory() as session, session.begin():
                with tenant_scope(tenant_id):
                    await barrier.wait()
                    return await service.handle_request(
                        _rpc_call(
                            "sage_run",
                            {"quote_id": quote_id, "idempotency_key": idem_key},
                        ),
                        principal=principal,
                        session=session,
                    )

        (res1, st1), (res2, st2) = await asyncio.gather(_worker(), _worker())
        assert {st1, st2} == {200}, f"unexpected statuses: {(st1, res1)}, {(st2, res2)}"
        sc1 = res1["result"]["structuredContent"]
        sc2 = res2["result"]["structuredContent"]
        assert shared_store.create_run_calls == 1
        assert sc1["run_id"] == sc2["run_id"]
        assert sorted([sc1["idempotent_replay"], sc2["idempotent_replay"]]) == [False, True]

        async with factory() as check_session, check_session.begin():
            with tenant_scope(tenant_id):
                count_res = await check_session.execute(
                    select(func.count())
                    .select_from(McpIdempotencyRecord)
                    .where(
                        McpIdempotencyRecord.tenant_id == tenant_id,
                        McpIdempotencyRecord.idempotency_key == idem_key,
                    )
                )
                assert count_res.scalar_one() == 1
    finally:
        await engine.dispose()
