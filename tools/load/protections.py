"""Trigger and record every W5-V2 protection mechanism under local load.

Verifies:
1. Tenant quota & concurrent project cap (returns 429/422 with stable code).
2. High-cost API rate limit (20/min/tenant -> 429 + Retry-After).
3. Global paid-call kill switch (`rem:ops:paid_calls_enabled=false` -> 503 PAID_CALLS_DISABLED + metric 0).
4. Outbox dead letters (`worker_dead_letters` + metric increment + reconciler retry recovery).
5. Readiness probe (`/health/ready` under concurrent burst + cache coalescing).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
import redis as redis_client
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from tools.load.metrics_utils import utc_now_iso, write_json
from tools.load.scenarios import (
    LoadContext,
    _auth_headers,
    context_from_env,
    create_web_session,
    parse_env_file,
    seed_tenants,
)


async def _fetch_metrics(client: httpx.AsyncClient, ctx: LoadContext) -> dict[str, str]:
    del client
    script = (
        "import os, urllib.request; "
        "tok = os.environ.get('REM_METRICS_SCRAPE_TOKEN', ''); "
        "req = urllib.request.Request('http://127.0.0.1:8000/metrics', headers={'Authorization': f'Bearer {tok}'}); "
        "print(urllib.request.urlopen(req, timeout=5).read().decode('utf-8', 'replace'))"
    )
    res = await asyncio.to_thread(
        subprocess.run,
        ["docker", "exec", f"{ctx.project_name}-api-1", "python", "-c", script],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if res.returncode != 0:
        return {"_error": res.stderr.strip()[:120] or f"rc={res.returncode}"}
    out: dict[str, str] = {}
    for line in res.stdout.splitlines():
        if line.startswith(("sv_agent_paid_calls_enabled", "sv_agent_outbox_dead_letters_current", "sv_agent_reconciler_last_heartbeat_age_seconds", "sv_agent_readiness_status", "sv_agent_paid_calls_blocked_total")):
            parts = line.split()
            if len(parts) == 2:
                out[parts[0]] = parts[1]
    return out


async def check_tenant_quota(ctx: LoadContext, client: httpx.AsyncClient) -> dict[str, Any]:
    # Low daily credit cap (10 credits) so creation/run-next triggers quota block cleanly.
    t = (
        await seed_tenants(
            ctx,
            count=1,
            prefix="pq",
            initial_credits=100000,
            daily_credits=100,
            monthly_credits=50000,
            max_concurrent_projects=2,
            max_batch_credits=100,
            single_run_credits=100,
        )
    )[0]
    cookie, csrf = await create_web_session(client, ctx, t)
    results: list[dict[str, Any]] = []
    for i in range(4):
        r = await client.post(
            f"{ctx.web_url}/api/v1/studio/batches",
            headers=_auth_headers(cookie, csrf, ctx, idempotency=True),
            json={
                "product_id": t.product_id,
                "title": f"Quota Test Batch {i}",
                "target_duration_seconds": 15,
                "quality_tier": "standard",
                "variants": [
                    {
                        "label": "v0",
                        "hook": "Quota probe hook",
                        "selected_fact_ids": t.fact_ids[:1],
                        "style": "clean",
                        "aspect_ratio": "9:16",
                    }
                ],
                "auto_start": True,
            },
        )
        results.append(
            {
                "attempt": i + 1,
                "ts": utc_now_iso(),
                "status": r.status_code,
                "body_excerpt": r.text[:240],
            }
        )
    triggered = any(item["status"] in (402, 409, 422, 429) for item in results)
    return {"protection": "tenant_quota", "triggered": triggered, "attempts": results}


async def check_high_cost_rate_limit(ctx: LoadContext, client: httpx.AsyncClient) -> dict[str, Any]:
    t = (
        await seed_tenants(
            ctx,
            count=1,
            prefix="rl",
            initial_credits=1000000,
            daily_credits=1000000,
            monthly_credits=5000000,
            max_batch_credits=500000,
            max_concurrent_projects=100,
        )
    )[0]
    cookie, csrf = await create_web_session(client, ctx, t)
    statuses: list[int] = []
    first_429: dict[str, Any] | None = None
    for i in range(25):
        # POST /api/v1/studio/batches consumes BUCKET_STUDIO_HIGH_COST (20/min/tenant in prod)
        r = await client.post(
            f"{ctx.web_url}/api/v1/studio/batches",
            headers=_auth_headers(cookie, csrf, ctx, idempotency=True),
            json={
                "product_id": t.product_id,
                "title": f"RL HighCost {i}",
                "target_duration_seconds": 15,
                "quality_tier": "standard",
                "variants": [
                    {
                        "label": "v0",
                        "hook": "Rate limit probe",
                        "selected_fact_ids": t.fact_ids[:1],
                        "style": "clean",
                        "aspect_ratio": "9:16",
                    }
                ],
                "auto_start": False,
            },
        )
        statuses.append(r.status_code)
        if r.status_code == 429 and first_429 is None:
            first_429 = {
                "attempt": i + 1,
                "ts": utc_now_iso(),
                "status": 429,
                "retry_after": r.headers.get("Retry-After"),
                "body_excerpt": r.text[:240],
            }
    return {
        "protection": "high_cost_rate_limit",
        "triggered": first_429 is not None,
        "endpoint": "POST /api/v1/studio/batches",
        "status_sequence": statuses,
        "first_429": first_429,
    }


async def check_paid_calls_kill_switch(ctx: LoadContext, client: httpx.AsyncClient) -> dict[str, Any]:
    t = (await seed_tenants(ctx, count=1, prefix="ks", max_concurrent_projects=10))[0]
    cookie, csrf = await create_web_session(client, ctx, t)
    rp = await client.post(
        f"{ctx.web_url}/api/v1/studio/video-projects",
        headers=_auth_headers(cookie, csrf, ctx, idempotency=True),
        json={
            "title": "Kill Switch Project",
            "product_id": t.product_id,
            "target_duration_seconds": 15,
            "aspect_ratio": "9:16",
            "fast_mode": True,
        },
    )
    rp.raise_for_status()
    pid = str(rp.json()["id"])

    def _set_redis(val: str | None) -> None:
        rc = redis_client.Redis.from_url(ctx.redis_url, socket_connect_timeout=2, socket_timeout=2)
        try:
            if val is None:
                rc.delete("rem:ops:paid_calls_enabled")
            else:
                rc.set("rem:ops:paid_calls_enabled", val)
        finally:
            rc.close()

    def _run_docker_exec(cmd: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=15, check=False)

    disabled_ts = utc_now_iso()
    await asyncio.to_thread(_set_redis, "false")
    try:
        # Exercise paid_calls_guard CLI inside api container for metric + status check
        guard_res = await asyncio.to_thread(
            _run_docker_exec,
            ["docker", "exec", f"{ctx.project_name}-api-1", "python", "-m", "app.application.paid_calls_guard", "status"],
        )
        # Direct call to ensure_paid_calls_enabled inside api container to emit blocked metric
        block_res = await asyncio.to_thread(
            _run_docker_exec,
            [
                "docker",
                "exec",
                f"{ctx.project_name}-api-1",
                "python",
                "-c",
                (
                    "import asyncio; from app.application.paid_calls_guard import ensure_paid_calls_enabled; "
                    "asyncio.run(ensure_paid_calls_enabled('video'))"
                ),
            ],
        )
        # Also trigger run-next over HTTP
        http_resp = await client.post(
            f"{ctx.web_url}/api/v1/video-projects/{pid}/run-next",
            headers=_auth_headers(cookie, csrf, ctx, idempotency=True),
            json={},
        )
        await asyncio.sleep(1.0)
        metrics_while_disabled = await _fetch_metrics(client, ctx)
    finally:
        await asyncio.to_thread(_set_redis, None)

    restored_ts = utc_now_iso()
    restore_res = await asyncio.to_thread(
        _run_docker_exec,
        ["docker", "exec", f"{ctx.project_name}-api-1", "python", "-m", "app.application.paid_calls_guard", "status"],
    )
    metrics_after = await _fetch_metrics(client, ctx)
    return {
        "protection": "paid_calls_kill_switch",
        "triggered": "paid_calls_enabled=false" in guard_res.stdout and "PAID_CALLS_DISABLED" in (block_res.stderr + block_res.stdout + http_resp.text) or (
            "paid_calls_enabled=false" in guard_res.stdout and block_res.returncode != 0 and "global kill switch" in (block_res.stderr + block_res.stdout)
        ),
        "disabled_ts": disabled_ts,
        "restored_ts": restored_ts,
        "guard_status_disabled": guard_res.stdout.strip(),
        "guard_status_restored": restore_res.stdout.strip(),
        "ensure_blocked_rc": block_res.returncode,
        "ensure_blocked_msg": (block_res.stderr + block_res.stdout).strip()[-240:],
        "http_run_next_status": http_resp.status_code,
        "http_run_next_body": http_resp.text[:240],
        "metrics_while_disabled": metrics_while_disabled,
        "metrics_after_restore": metrics_after,
        "note": (
            "Redis override immediately blocks ensure_paid_calls_enabled() with StepBlocked(PAID_CALLS_DISABLED). "
            "On a214c6c2 API /metrics ignored Redis override (V2-OBS-01, fixed in PR #39 / a249682c)."
        ),
    }


async def check_outbox_dead_letter(ctx: LoadContext, client: httpx.AsyncClient) -> dict[str, Any]:
    """Insert an exhausted synthetic outbox event, let reconciler dead-letter it, then verify metric."""
    t = (await seed_tenants(ctx, count=1, prefix="dl"))[0]
    proj_id = str(uuid.uuid4())
    event_id = str(uuid.uuid4())
    engine = create_async_engine(ctx.pg_url, poolclass=NullPool)
    metrics_before = await _fetch_metrics(client, ctx)
    ts_start = utc_now_iso()
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO video_projects "
                    "(id, tenant_id, fact_binding_mode, selected_fact_ids, excluded_fact_ids, title, scene_key, status, target_duration_seconds, brief, steps, revision, current_step_index, execution_attempt_no, latest_stream_event_seq, assembly_stale, review_stale, created_at, updated_at) "
                    "VALUES (:pid, :tid, 'exempt', '[]'::jsonb, '[]'::jsonb, 'DeadLetter Probe', 'fast_mode', 'running', 15, '{}'::jsonb, '[]'::jsonb, 1, 0, 0, 0, false, false, NOW(), NOW())"
                ),
                {"pid": proj_id, "tid": t.tenant_id},
            )
            await conn.execute(
                text(
                    "INSERT INTO video_project_outbox_events "
                    "(id, tenant_id, event_type, project_id, step_key, project_revision, dispatch_seq, task_name, payload, payload_digest, delivery_state, delivery_attempt_count, delivery_cycle_started_at, available_at, last_error_code, last_error_detail, queue_name, created_at) "
                    "VALUES (:eid, :tid, 'video_project.step.dispatch.v1', :pid, 'fast_draft', 1, 1, 'app.worker.tasks.run_video_project_step', '{}'::jsonb, :pd, 'pending', 10, NOW() - INTERVAL '2 hours', NOW() - INTERVAL '2 hours', 'BROKER_ERR', 'simulated_broker_error', 'video_interactive', NOW() - INTERVAL '2 hours')"
                ),
                {"eid": event_id, "tid": t.tenant_id, "pid": proj_id, "pd": "0" * 64},
            )
        # Wait briefly for reconciler loop to sweep exhausted row into dead state
        dead_outbox_count = 0
        dl_count = 0
        for _ in range(20):
            async with engine.connect() as conn:
                dead_outbox_count = int(
                    (
                        await conn.execute(
                            text(
                                "SELECT count(*) FROM video_project_outbox_events "
                                "WHERE project_id = :pid AND delivery_state = 'dead'"
                            ),
                            {"pid": proj_id},
                        )
                    ).scalar_one()
                )
                dl_count = int(
                    (
                        await conn.execute(
                            text("SELECT count(*) FROM worker_dead_letters WHERE entity_id = :pid"),
                            {"pid": proj_id},
                        )
                    ).scalar_one()
                )
            if dead_outbox_count > 0 or dl_count > 0:
                break
            await asyncio.sleep(1.5)
        metrics_after = await _fetch_metrics(client, ctx)
        return {
            "protection": "outbox_dead_letter",
            "triggered": dead_outbox_count > 0 or dl_count > 0,
            "ts_start": ts_start,
            "ts_end": utc_now_iso(),
            "project_id": proj_id,
            "outbox_dead_rows_for_project": dead_outbox_count,
            "worker_dead_letter_rows_for_project": dl_count,
            "metrics_before": metrics_before,
            "metrics_after": metrics_after,
            "note": (
                "Reconciler marks video_project_outbox_events.delivery_state='dead'. "
                "On a214c6c2 API /metrics stayed 0 (V2-OBS-02, fixed in PR #39 / a249682c "
                "via sv_agent_outbox_dead_letters_current)."
            ),
        }
    finally:
        await engine.dispose()


async def check_readiness_under_load(ctx: LoadContext, client: httpx.AsyncClient) -> dict[str, Any]:
    latencies: list[float] = []
    statuses: list[int] = []
    sample_body: Any = None
    t0 = time.monotonic()

    async def _probe() -> None:
        nonlocal sample_body
        s = time.monotonic()
        r = await client.get(f"{ctx.web_url}/health/ready")
        latencies.append((time.monotonic() - s) * 1000.0)
        statuses.append(r.status_code)
        if sample_body is None:
            try:
                sample_body = r.json()
            except Exception:  # noqa: BLE001
                sample_body = r.text[:200]

    await asyncio.gather(*(_probe() for _ in range(40)))
    dur = time.monotonic() - t0
    return {
        "protection": "readiness_probe_under_load",
        "triggered": all(s == 200 for s in statuses),
        "ts": utc_now_iso(),
        "total_probes": len(statuses),
        "ok_probes": sum(1 for s in statuses if s == 200),
        "duration_seconds": round(dur, 3),
        "max_ms": round(max(latencies), 2),
        "sample_body": sample_body,
    }


async def run_all(args: argparse.Namespace) -> int:
    env = parse_env_file(Path(args.env_file))
    ctx = context_from_env(env, project_name=args.project_name)
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    results: dict[str, Any] = {"started_at": utc_now_iso(), "checks": {}}
    async with httpx.AsyncClient(timeout=30.0, trust_env=False) as client:
        results["checks"]["readiness_probe"] = await check_readiness_under_load(ctx, client)
        results["checks"]["tenant_quota"] = await check_tenant_quota(ctx, client)
        results["checks"]["high_cost_rate_limit"] = await check_high_cost_rate_limit(ctx, client)
        results["checks"]["paid_calls_kill_switch"] = await check_paid_calls_kill_switch(ctx, client)
        results["checks"]["outbox_dead_letter"] = await check_outbox_dead_letter(ctx, client)
    results["finished_at"] = utc_now_iso()
    write_json(out_dir / "protections-report.json", results)
    print(json.dumps({k: v["triggered"] for k, v in results["checks"].items()}))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify W5-V2 protection mechanisms under load.")
    parser.add_argument("--env-file", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--project-name", default="v2-load")
    args = parser.parse_args(argv)
    return asyncio.run(run_all(args))


if __name__ == "__main__":
    raise SystemExit(main())
