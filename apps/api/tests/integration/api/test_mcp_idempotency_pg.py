"""Integration & concurrency tests for PostgreSQL-backed MCP idempotency (CF-01 + B6)."""

from __future__ import annotations

import asyncio
import base64
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.adapters.db.mcp_idempotency_models import McpIdempotencyRecord
from app.adapters.db.mcp_idempotency_repository import McpIdempotencyRepository
from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.tenant_guard import tenant_scope
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.mcp import McpPrincipal, McpService
from app.adapters.mcp.models import McpRunRecord
from app.domain.common.safe_projection import UnsafeProjectionValueError
from app.domain.video.projects import FactBindingMode, VideoProject
from app.domain.video.scenes import SceneKey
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
    session: AsyncSession,
    *,
    workflow: str = "script-fact-validation",
    inputs: dict[str, Any] | None = None,
) -> str:
    default_inputs: dict[str, Any] = (
        {"script_text": "hello world"} if workflow == "script-fact-validation" else {"prompt": "conc"}
    )
    res, st = await service.handle_request(
        _rpc_call("sage_quote", {"workflow": workflow, "inputs": inputs or default_inputs}),
        principal=principal,
        session=session,
    )
    assert st == 200, res
    return str(res["result"]["structuredContent"]["quote_id"])


@pytest.mark.no_test_tenant_scope
async def test_pg_idempotency_cross_restart_conflict_pending_ttl_and_isolation() -> None:
    conc_url = os.environ.get("SV_CONCURRENCY_TEST_DATABASE_URL") or os.environ["TEST_DATABASE_URL"]
    engine = create_async_engine(conc_url, pool_pre_ping=True)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    tenant_a = uuid4()
    tenant_b = uuid4()
    idem_key = f"idem-pg-{uuid4().hex[:10]}"
    now = datetime(2026, 12, 26, 12, 0, 0, tzinfo=UTC)
    clock_box = [now]

    async with factory() as s_a1, s_a1.begin():
        await _ensure_tenant(s_a1, tenant_a, "CF01 Tenant A")
        await _ensure_tenant(s_a1, tenant_b, "CF01 Tenant B")
        proj_a = VideoProject.create(
            scene=SceneKey.FAST_MODE,
            title="CF01 Review Project",
            brief={"prompt": "test"},
            fact_binding_mode=FactBindingMode.EXEMPT,
            now=now,
        )
        with tenant_scope(tenant_a):
            await VideoProjectRepository(s_a1, tenant_id=tenant_a).add(proj_a)

    try:
        p_a = McpPrincipal(actor_id="actor-a", tenant_id=tenant_a, scopes=frozenset({"store.mcp"}))
        p_b = McpPrincipal(actor_id="actor-b", tenant_id=tenant_b, scopes=frozenset({"store.mcp"}))

        svc_1 = McpService(settings, clock=lambda: clock_box[0])
        async with factory() as s_a1, s_a1.begin():
            with tenant_scope(tenant_a):
                q1 = await _create_quote(
                    svc_1,
                    p_a,
                    s_a1,
                    workflow="video-quality-review",
                    inputs={"project_id": str(proj_a.id)},
                )
                q2 = await _create_quote(svc_1, p_a, s_a1, workflow="script-fact-validation")
                r1_res, r1_st = await svc_1.handle_request(
                    _rpc_call("sage_run", {"quote_id": q1, "idempotency_key": idem_key}),
                    principal=p_a,
                    session=s_a1,
                )
        assert r1_st == 200
        run_id = r1_res["result"]["structuredContent"]["run_id"]
        assert r1_res["result"]["structuredContent"]["idempotent_replay"] is False

        # Simulate process restart: brand-new McpService & fresh session with zero in-memory state.
        svc_2 = McpService(settings, clock=lambda: clock_box[0])
        async with factory() as s_a2, s_a2.begin():
            with tenant_scope(tenant_a):
                replay_res, replay_st = await svc_2.handle_request(
                    _rpc_call("sage_run", {"quote_id": q1, "idempotency_key": idem_key}),
                    principal=p_a,
                    session=s_a2,
                )
            assert replay_st == 200
            assert replay_res["result"]["structuredContent"]["run_id"] == run_id
            assert replay_res["result"]["structuredContent"]["idempotent_replay"] is True

            # Mismatched quote_id -> 409 IDEMPOTENCY_CONFLICT
            with tenant_scope(tenant_a):
                conflict_res, conflict_st = await svc_2.handle_request(
                    _rpc_call("sage_run", {"quote_id": q2, "idempotency_key": idem_key}),
                    principal=p_a,
                    session=s_a2,
                )
            assert conflict_st == 409
            assert conflict_res["error"]["data"]["sage_code"] == "IDEMPOTENCY_CONFLICT"

        # Cross-tenant isolation: Tenant B in a separate tenant session uses same idempotency_key independently.
        async with factory() as s_b, s_b.begin():
            with tenant_scope(tenant_b):
                q_b = await _create_quote(svc_2, p_b, s_b, workflow="script-fact-validation")
                rb_res, rb_st = await svc_2.handle_request(
                    _rpc_call("sage_run", {"quote_id": q_b, "idempotency_key": idem_key}),
                    principal=p_b,
                    session=s_b,
                )
            assert rb_st == 200
            assert rb_res["result"]["structuredContent"]["run_id"] != run_id
            assert rb_res["result"]["structuredContent"]["idempotent_replay"] is False

        # Pending in-flight placeholder -> 409 IDEMPOTENCY_CONFLICT, never creates run.
        pending_key = f"idem-pending-{uuid4().hex[:10]}"
        repo = McpIdempotencyRepository()
        async with factory() as s_a3, s_a3.begin():
            with tenant_scope(tenant_a):
                q_pending = await _create_quote(svc_2, p_a, s_a3, workflow="script-fact-validation")
                claimed_id = await repo.try_claim(
                    s_a3,
                    tenant_id=tenant_a,
                    idempotency_key=pending_key,
                    quote_id=q_pending,
                    now=now,
                    expires_at=now + timedelta(hours=24),
                )
                assert claimed_id is not None
                await s_a3.flush()
                pending_res, pending_st = await svc_2.handle_request(
                    _rpc_call("sage_run", {"quote_id": q_pending, "idempotency_key": pending_key}),
                    principal=p_a,
                    session=s_a3,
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
                        s_a3,
                        tenant_id=tenant_a,
                        record_id=claimed_id,
                        run_id="run-bad",
                        response_payload=bad_payload,
                        now=now,
                    )

        # After 24h TTL expires, same key creates a brand-new run.
        clock_box[0] = now + timedelta(hours=24, seconds=1)
        async with factory() as s_a4, s_a4.begin():
            with tenant_scope(tenant_a):
                q_after = await _create_quote(svc_1, p_a, s_a4, workflow="script-fact-validation")
                new_res, new_st = await svc_1.handle_request(
                    _rpc_call("sage_run", {"quote_id": q_after, "idempotency_key": idem_key}),
                    principal=p_a,
                    session=s_a4,
                )
            assert new_st == 200
            assert new_res["result"]["structuredContent"]["run_id"] != run_id
            assert new_res["result"]["structuredContent"]["idempotent_replay"] is False
    finally:
        await engine.dispose()


async def test_pg_idempotency_two_concurrent_requests_create_single_run() -> None:
    conc_url = os.environ.get("SV_CONCURRENCY_TEST_DATABASE_URL")
    assert conc_url, "SV_CONCURRENCY_TEST_DATABASE_URL must be configured"

    engine = create_async_engine(conc_url, pool_pre_ping=True)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    tenant_id = uuid4()
    idem_key = f"idem-conc-{uuid4().hex[:12]}"
    now = datetime(2026, 12, 26, 12, 0, 0, tzinfo=UTC)

    try:
        principal = McpPrincipal(
            actor_id="actor-conc",
            tenant_id=tenant_id,
            scopes=frozenset({"store.mcp"}),
        )
        service = McpService(settings, clock=lambda: now)
        async with factory() as seed_session, seed_session.begin():
            await _ensure_tenant(seed_session, tenant_id, "CF01 Concurrency Tenant")
            with tenant_scope(tenant_id):
                await PointsLedgerRepository(seed_session, tenant_id=tenant_id).set_tenant_synthetic_credit_limit(5000)
                quote_id = await _create_quote(
                    service,
                    principal,
                    seed_session,
                    workflow="fast-draft",
                    inputs={"prompt": "concurrency test"},
                )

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
                run_count = await check_session.scalar(
                    select(func.count())
                    .select_from(McpRunRecord)
                    .where(
                        McpRunRecord.tenant_id == tenant_id,
                        McpRunRecord.quote_id == quote_id,
                    )
                )
                assert int(run_count or 0) == 1
    finally:
        await engine.dispose()


@pytest.mark.no_test_tenant_scope
async def test_mcp_upload_limits_idempotency_24h_and_tenant_isolation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conc_url = os.environ.get("SV_CONCURRENCY_TEST_DATABASE_URL") or os.environ["TEST_DATABASE_URL"]
    engine = create_async_engine(conc_url, pool_pre_ping=True)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    tenant_a = uuid4()
    tenant_b = uuid4()
    idem_key = f"idem-1-{uuid4().hex[:8]}"
    min_png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    monkeypatch.setattr(settings, "mcp_appeal_window_hours", 72)
    now = datetime(2026, 12, 26, 0, 0, 0, tzinfo=UTC)
    clock_box = [now]
    service = McpService(settings, clock=lambda: clock_box[0])
    p_a = McpPrincipal(actor_id="actor-a", tenant_id=tenant_a, scopes=frozenset({"store.mcp"}))
    p_a2 = McpPrincipal(actor_id="actor-a2", tenant_id=tenant_a, scopes=frozenset({"store.mcp"}))
    p_b = McpPrincipal(actor_id="actor-b", tenant_id=tenant_b, scopes=frozenset({"store.mcp"}))

    try:
        async with factory() as seed_s, seed_s.begin():
            await _ensure_tenant(seed_s, tenant_a, "PG Contract Tenant A")
            await _ensure_tenant(seed_s, tenant_b, "PG Contract Tenant B")
            proj = VideoProject.create(
                scene=SceneKey.FAST_MODE,
                title="PG Contract Review Seed",
                brief={"prompt": "test"},
                fact_binding_mode=FactBindingMode.EXEMPT,
                now=now,
            )
            with tenant_scope(tenant_a):
                await VideoProjectRepository(seed_s, tenant_id=tenant_a).add(proj)

        async with factory() as s_a, s_a.begin():
            with tenant_scope(tenant_a):
                mp4_res, mp4_st = await service.handle_request(
                    _rpc_call(
                        "sage_upload",
                        {
                            "filename": "clip.mp4",
                            "content_base64": base64.b64encode(b"\x00\x00\x00\x18ftypmp42").decode(),
                            "purpose": "input",
                        },
                    ),
                    principal=p_a,
                    session=s_a,
                )
            assert mp4_st == 400
            assert "video-projects" in mp4_res["error"]["message"]

            big_appeal = min_png + b"\x00" * (5 * 1024 * 1024)
            with tenant_scope(tenant_a):
                big_res, big_st = await service.handle_request(
                    _rpc_call(
                        "sage_upload",
                        {
                            "filename": "appeal.png",
                            "content_base64": base64.b64encode(big_appeal).decode(),
                            "purpose": "appeal",
                        },
                    ),
                    principal=p_a,
                    session=s_a,
                )
            assert big_st == 413
            assert big_res["error"]["data"]["sage_code"] == "desktop-request-too-large"

            with tenant_scope(tenant_a):
                up_res, up_st = await service.handle_request(
                    _rpc_call(
                        "sage_upload",
                        {
                            "filename": "product.png",
                            "content_base64": base64.b64encode(min_png).decode(),
                            "purpose": "input",
                        },
                    ),
                    principal=p_a,
                    session=s_a,
                )
            assert up_st == 200
            file_id = up_res["result"]["structuredContent"]["file_id"]

            with tenant_scope(tenant_a):
                q1_res, q1_st = await service.handle_request(
                    _rpc_call(
                        "sage_quote",
                        {
                            "workflow": "video-quality-review",
                            "inputs": {"project_id": str(proj.id)},
                            "file_ids": [file_id],
                        },
                    ),
                    principal=p_a,
                    session=s_a,
                )
                assert q1_st == 200, q1_res
                q1 = str(q1_res["result"]["structuredContent"]["quote_id"])
                q2 = await _create_quote(service, p_a, s_a, workflow="script-fact-validation")
                r1_res, r1_st = await service.handle_request(
                    _rpc_call("sage_run", {"quote_id": q1, "idempotency_key": idem_key}),
                    principal=p_a,
                    session=s_a,
                )
            assert r1_st == 200
            run_id = r1_res["result"]["structuredContent"]["run_id"]
            assert r1_res["result"]["structuredContent"]["idempotent_replay"] is False
            assert file_id

            with tenant_scope(tenant_a):
                replay_res, replay_st = await service.handle_request(
                    _rpc_call("sage_run", {"quote_id": q1, "idempotency_key": idem_key}),
                    principal=p_a,
                    session=s_a,
                )
            assert replay_st == 200
            assert replay_res["result"]["structuredContent"]["run_id"] == run_id
            assert replay_res["result"]["structuredContent"]["idempotent_replay"] is True

            with tenant_scope(tenant_a):
                conflict_res, conflict_st = await service.handle_request(
                    _rpc_call("sage_run", {"quote_id": q2, "idempotency_key": idem_key}),
                    principal=p_a,
                    session=s_a,
                )
            assert conflict_st == 409
            assert conflict_res["error"]["data"]["sage_code"] == "IDEMPOTENCY_CONFLICT"

        async with factory() as s_b, s_b.begin():
            with tenant_scope(tenant_b):
                other_res, other_st = await service.handle_request(
                    _rpc_call("sage_get_run", {"run_id": run_id}),
                    principal=p_b,
                    session=s_b,
                )
            assert other_st == 404
            assert other_res["error"]["data"]["sage_code"] == "RUN_NOT_FOUND"

        async with factory() as s_a2, s_a2.begin():
            with tenant_scope(tenant_a):
                r_acc_res, r_acc_st = await service.handle_request(
                    _rpc_call("sage_run", {"quote_id": q2, "idempotency_key": f"idem-acc-{uuid4().hex[:8]}"}),
                    principal=p_a,
                    session=s_a2,
                )
            assert r_acc_st == 200
            accept_run_id = r_acc_res["result"]["structuredContent"]["run_id"]

            with tenant_scope(tenant_a):
                self_acc, self_st = await service.handle_request(
                    _rpc_call("sage_accept", {"run_id": accept_run_id}),
                    principal=p_a,
                    session=s_a2,
                )
            assert self_st == 409
            assert self_acc["error"]["data"]["sage_code"] == "INDEPENDENT_RECIPIENT_REQUIRED"

            with tenant_scope(tenant_a):
                ind_acc, ind_st = await service.handle_request(
                    _rpc_call("sage_accept", {"run_id": accept_run_id}),
                    principal=p_a2,
                    session=s_a2,
                )
            assert ind_st == 200
            assert ind_acc["result"]["structuredContent"]["accepted"] is True

            clock_box[0] = clock_box[0] + timedelta(hours=24, seconds=1)
            with tenant_scope(tenant_a):
                q3 = await _create_quote(
                    service,
                    p_a,
                    s_a2,
                    workflow="video-quality-review",
                    inputs={"project_id": str(proj.id)},
                )
                new_res, new_st = await service.handle_request(
                    _rpc_call("sage_run", {"quote_id": q3, "idempotency_key": idem_key}),
                    principal=p_a,
                    session=s_a2,
                )
            assert new_st == 200
            assert new_res["result"]["structuredContent"]["run_id"] != run_id
            assert new_res["result"]["structuredContent"]["idempotent_replay"] is False
    finally:
        await engine.dispose()
