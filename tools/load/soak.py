"""Continuous mixed-workload leak soak runner (>=60 minutes) for W5-V2."""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import time
from collections import Counter
from pathlib import Path
from typing import Any

import httpx

from tools.load.metrics_utils import (
    analyze_soak_series,
    utc_now_iso,
    write_csv,
    write_json,
)
from tools.load.scenarios import (
    LoadContext,
    _auth_headers,
    context_from_env,
    create_web_session,
    parse_env_file,
    sample_infra_telemetry,
    seed_tenants,
)


def _count_container_fds_and_tmp(container: str) -> tuple[int, int]:
    try:
        res = subprocess.run(
            [
                "docker",
                "exec",
                container,
                "sh",
                "-c",
                "echo $(ls /proc/1/fd 2>/dev/null | wc -l) $(find /tmp /workspace/outputs -maxdepth 3 \\( -name '.tmp-*' -o -name 'review-*.zip' -o -name '.contact-sheet-*' \\) 2>/dev/null | wc -l)",
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if res.returncode != 0:
            return -1, -1
        parts = res.stdout.strip().split()
        if len(parts) == 2:
            return int(parts[0]), int(parts[1])
    except (subprocess.TimeoutExpired, OSError, ValueError):
        pass
    return -1, -1


async def collect_soak_sample(ctx: LoadContext, elapsed_s: float, counters: dict[str, int]) -> dict[str, Any]:
    tel = await sample_infra_telemetry(ctx)
    docker_map = tel.get("docker", {})
    api_fds, api_tmp = await asyncio.to_thread(_count_container_fds_and_tmp, f"{ctx.project_name}-api-1")
    wrk_fds, wrk_tmp = await asyncio.to_thread(_count_container_fds_and_tmp, f"{ctx.project_name}-worker-1")
    redis_info = tel.get("redis", {})
    return {
        "ts": utc_now_iso(),
        "elapsed_s": round(elapsed_s, 1),
        "req_ok": counters.get("ok", 0),
        "req_err": counters.get("err", 0),
        "api_mem_mib": docker_map.get("api", {}).get("mem_mib", 0.0),
        "api_cpu_pct": docker_map.get("api", {}).get("cpu_pct", 0.0),
        "worker_mem_mib": docker_map.get("worker", {}).get("mem_mib", 0.0),
        "worker_cpu_pct": docker_map.get("worker", {}).get("cpu_pct", 0.0),
        "reconciler_mem_mib": docker_map.get("reconciler", {}).get("mem_mib", 0.0),
        "postgres_mem_mib": docker_map.get("postgres", {}).get("mem_mib", 0.0),
        "redis_mem_container_mib": docker_map.get("redis", {}).get("mem_mib", 0.0),
        "web_mem_mib": docker_map.get("web", {}).get("mem_mib", 0.0),
        "mcp_mem_mib": docker_map.get("mcp-gateway", {}).get("mem_mib", 0.0),
        "pg_total_conns": tel.get("pg_total_conns", 0),
        "pg_idle_in_tx": tel.get("pg_states", {}).get("idle in transaction", 0),
        "redis_used_mib": redis_info.get("used_memory_mib", 0.0),
        "redis_rss_mib": redis_info.get("used_memory_rss_mib", 0.0),
        "redis_clients": redis_info.get("connected_clients", 0),
        "api_fds": api_fds,
        "api_tmp_files": api_tmp,
        "worker_fds": wrk_fds,
        "worker_tmp_files": wrk_tmp,
        "active_sse_leases": tel.get("active_sse_leases", 0),
        "dead_letters": tel.get("dead_letters", 0),
    }


async def run_soak(args: argparse.Namespace) -> int:
    env = parse_env_file(Path(args.env_file))
    ctx = context_from_env(env, project_name=args.project_name)
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    tenants = await seed_tenants(ctx, count=4, prefix="soak", max_concurrent_projects=500, daily_credits=5000000, monthly_credits=50000000)
    duration_s = float(args.duration_seconds)
    sample_interval = float(args.sample_interval)
    samples: list[dict[str, Any]] = []
    counters: Counter[str] = Counter()
    stop_event = asyncio.Event()
    started_at = utc_now_iso()
    t0 = time.monotonic()

    async with httpx.AsyncClient(timeout=20.0, trust_env=False) as client:
        sessions = [await create_web_session(client, ctx, t) for t in tenants]
        # Seed one project per tenant for SSE subscriptions
        proj_ids: list[str] = []
        for idx, t in enumerate(tenants):
            c, cs = sessions[idx]
            rp = await client.post(
                f"{ctx.web_url}/api/v1/studio/video-projects",
                headers=_auth_headers(c, cs, ctx, idempotency=True),
                json={
                    "title": f"Soak Target {idx}",
                    "product_id": t.product_id,
                    "target_duration_seconds": 15,
                    "aspect_ratio": "9:16",
                    "fast_mode": False,
                },
            )
            rp.raise_for_status()
            proj_ids.append(str(rp.json()["id"]))

        async def _browse_loop(wid: int) -> None:
            tidx = wid % len(tenants)
            cookie, csrf = sessions[tidx]
            headers = _auth_headers(cookie, csrf, ctx)
            paths = (
                "/api/v1/auth/session",
                "/api/v1/studio/products?limit=20",
                "/api/v1/studio/video-projects?limit=20",
                "/api/v1/studio/media-assets?limit=20",
                "/api/v1/credits/balance",
                "/health/ready",
            )
            i = 0
            while not stop_event.is_set():
                p = paths[i % len(paths)]
                i += 1
                try:
                    r = await client.get(f"{ctx.web_url}{p}", headers=headers)
                    if r.status_code == 200:
                        counters["ok"] += 1
                    else:
                        counters["err"] += 1
                except Exception:  # noqa: BLE001
                    counters["err"] += 1
                await asyncio.sleep(0.6)

        async def _mcp_loop(wid: int) -> None:
            tenant = tenants[wid % len(tenants)]
            headers = {
                "Authorization": f"Bearer {tenant.mcp_api_key}",
                "X-Billing-Account": tenant.billing_account_id,
                "Content-Type": "application/json",
            }
            while not stop_event.is_set():
                try:
                    r = await client.post(
                        f"{ctx.mcp_url}/mcp/v1",
                        headers=headers,
                        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
                    )
                    if r.status_code == 200:
                        counters["ok"] += 1
                    else:
                        counters["err"] += 1
                except Exception:  # noqa: BLE001
                    counters["err"] += 1
                await asyncio.sleep(1.5)

        async def _sse_loop(wid: int) -> None:
            tidx = wid % len(tenants)
            cookie, csrf = sessions[tidx]
            pid = proj_ids[tidx]
            while not stop_event.is_set():
                try:
                    async with client.stream(
                        "GET",
                        f"{ctx.web_url}/api/v1/video-projects/{pid}/events/stream",
                        headers=_auth_headers(cookie, csrf, ctx),
                    ) as resp:
                        if resp.status_code != 200:
                            counters["err"] += 1
                            await asyncio.sleep(5.0)
                            continue
                        counters["ok"] += 1
                        end_t = time.monotonic() + 25.0
                        async for _line in resp.aiter_lines():
                            if stop_event.is_set() or time.monotonic() >= end_t:
                                break
                except Exception:  # noqa: BLE001
                    counters["err"] += 1
                await asyncio.sleep(1.0)

        async def _sampler_loop() -> None:
            while not stop_event.is_set():
                elapsed = time.monotonic() - t0
                sample = await collect_soak_sample(ctx, elapsed, dict(counters))
                samples.append(sample)
                # Persist incrementally so crashes never lose already-collected curves
                write_csv(out_dir / "soak-samples.csv", samples)
                if len(samples) == 1 or len(samples) % 10 == 0:
                    print(
                        f"[soak] t={sample['elapsed_s']:.0f}s/{duration_s:.0f}s "
                        f"ok={sample['req_ok']} err={sample['req_err']} "
                        f"api_mem={sample['api_mem_mib']}MiB wrk_mem={sample['worker_mem_mib']}MiB "
                        f"pg={sample['pg_total_conns']} redis={sample['redis_used_mib']}MiB "
                        f"fds={sample['api_fds']}/{sample['worker_fds']} tmp={sample['api_tmp_files']}/{sample['worker_tmp_files']}",
                        flush=True,
                    )
                remaining = duration_s - (time.monotonic() - t0)
                if remaining <= 0:
                    stop_event.set()
                    break
                await asyncio.sleep(min(sample_interval, remaining))

        workers = [
            asyncio.create_task(_sampler_loop()),
            asyncio.create_task(_browse_loop(0)),
            asyncio.create_task(_browse_loop(1)),
            asyncio.create_task(_browse_loop(2)),
            asyncio.create_task(_browse_loop(3)),
            asyncio.create_task(_mcp_loop(0)),
            asyncio.create_task(_sse_loop(0)),
            asyncio.create_task(_sse_loop(1)),
        ]
        await asyncio.sleep(duration_s)
        stop_event.set()
        for w in workers:
            w.cancel()
        await asyncio.gather(*workers, return_exceptions=True)

        # Final sample after workload stops
        final_sample = await collect_soak_sample(ctx, time.monotonic() - t0, dict(counters))
        samples.append(final_sample)

    actual_elapsed = time.monotonic() - t0
    metrics_to_analyze = (
        "api_mem_mib",
        "worker_mem_mib",
        "reconciler_mem_mib",
        "postgres_mem_mib",
        "redis_used_mib",
        "pg_total_conns",
        "api_fds",
        "worker_fds",
        "api_tmp_files",
        "worker_tmp_files",
    )
    analysis = {k: analyze_soak_series(samples, metric_key=k) for k in metrics_to_analyze}
    summary = {
        "started_at": started_at,
        "finished_at": utc_now_iso(),
        "requested_duration_seconds": duration_s,
        "actual_duration_seconds": round(actual_elapsed, 2),
        "sample_count": len(samples),
        "req_ok": counters["ok"],
        "req_err": counters["err"],
        "analysis": analysis,
    }
    write_csv(out_dir / "soak-samples.csv", samples)
    write_json(out_dir / "soak-summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run continuous leak-soak test against v2-load stack.")
    parser.add_argument("--env-file", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--project-name", default="v2-load")
    parser.add_argument("--duration-seconds", type=float, default=3660.0)
    parser.add_argument("--sample-interval", type=float, default=30.0)
    args = parser.parse_args(argv)
    return asyncio.run(run_soak(args))


if __name__ == "__main__":
    raise SystemExit(main())
