"""Stepped-concurrency load testing runner covering all 7 W5-V2 scenarios.

Uses only stdlib + repo dependencies (`httpx`, `asyncio`, `sqlalchemy`, `redis`,
`cryptography`). Runs strictly against the isolated local `v2-load` stack.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import hmac
import json
import subprocess
import time
import uuid
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import redis as redis_client
from cryptography.fernet import Fernet
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from tools.load.d13_ticket import mint_d13_ticket
from tools.load.metrics_utils import (
    percentile,
    summarize_latencies,
    utc_now_iso,
    write_csv,
    write_json,
)


def parse_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def _hmac_hex(key: bytes, domain: str, value: str) -> str:
    return hmac.new(key, f"{domain}:{value}".encode(), hashlib.sha256).hexdigest()


@dataclass
class SeededTenant:
    tenant_id: str
    billing_account_id: str
    user_id: str
    subject: str
    product_id: str
    fact_ids: list[str]
    mcp_api_key: str
    parent_project_id: str | None = None


@dataclass
class LoadContext:
    web_url: str
    api_url: str
    mcp_url: str
    fake_url: str
    pg_url: str
    redis_url: str
    ticket_issuer: str
    ticket_audience: str
    ticket_secret: str
    web_session_secret: bytes
    identity_hash_key: bytes
    encryption_key: str
    metrics_token: str
    project_name: str
    origin: str


def context_from_env(env: dict[str, str], *, project_name: str = "v2-load") -> LoadContext:
    web_port = env.get("REM_WEB_BIND_PORT", "15080")
    mcp_port = env.get("REM_MCP_BIND_PORT", "15081")
    api_port = env.get("REM_LOAD_API_PORT", "15085")
    fake_port = env.get("REM_LOAD_FAKE_PORT", "15090")
    pg_port = env.get("REM_LOAD_PG_PORT", "15432")
    redis_port = env.get("REM_LOAD_REDIS_PORT", "15637")
    pg_pass = env["REM_POSTGRES_PASSWORD"]
    redis_pass = env["REM_REDIS_PASSWORD"]
    return LoadContext(
        web_url=f"http://127.0.0.1:{web_port}",
        api_url=f"http://127.0.0.1:{api_port}",
        mcp_url=f"http://127.0.0.1:{mcp_port}",
        fake_url=f"http://127.0.0.1:{fake_port}",
        pg_url=f"postgresql+asyncpg://reverse_engineer_mode:{pg_pass}@127.0.0.1:{pg_port}/reverse_engineer_mode",
        redis_url=f"redis://:{redis_pass}@127.0.0.1:{redis_port}/0",
        ticket_issuer=env.get("REM_WEB_TICKET_ISSUER", "sage-load"),
        ticket_audience=env.get("REM_WEB_TICKET_AUDIENCE", "sv-agent-studio-load"),
        ticket_secret=env["REM_WEB_TICKET_SECRET"],
        web_session_secret=env["REM_WEB_SESSION_SECRET"].encode("utf-8"),
        identity_hash_key=env["REM_IDENTITY_HASH_KEY"].encode("utf-8"),
        encryption_key=env["REM_CREDENTIAL_ENCRYPTION_KEY"],
        metrics_token=env["REM_METRICS_SCRAPE_TOKEN"],
        project_name=project_name,
        origin=f"http://127.0.0.1:{web_port}",
    )


def sample_docker_stats(project_prefix: str = "v2-load") -> dict[str, dict[str, float]]:
    """Capture CPU %, memory MiB, memory limit MiB, and PIDs for matching containers."""
    try:
        res = subprocess.run(
            [
                "docker",
                "stats",
                "--no-stream",
                "--format",
                "{{.Name}}|{{.CPUPerc}}|{{.MemUsage}}|{{.PIDs}}",
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError):
        return {}
    if res.returncode != 0:
        return {}

    def _to_mib(raw: str) -> float:
        s = raw.strip()
        for unit, factor in (("GiB", 1024.0), ("MiB", 1.0), ("KiB", 1.0 / 1024.0), ("B", 1.0 / (1024.0 * 1024.0))):
            if s.endswith(unit):
                try:
                    return float(s[: -len(unit)].strip()) * factor
                except ValueError:
                    return 0.0
        return 0.0

    out: dict[str, dict[str, float]] = {}
    for line in res.stdout.splitlines():
        parts = line.split("|")
        if len(parts) != 4:
            continue
        name, cpu_s, mem_s, pids_s = parts
        if not name.startswith(project_prefix):
            continue
        svc = name.removeprefix(f"{project_prefix}-").removesuffix("-1")
        mem_used_s, _, mem_lim_s = mem_s.partition("/")
        try:
            cpu_pct = float(cpu_s.strip().rstrip("%"))
        except ValueError:
            cpu_pct = 0.0
        try:
            pids = float(pids_s.strip())
        except ValueError:
            pids = 0.0
        out[svc] = {
            "cpu_pct": round(cpu_pct, 2),
            "mem_mib": round(_to_mib(mem_used_s), 2),
            "mem_limit_mib": round(_to_mib(mem_lim_s), 2),
            "pids": pids,
        }
    return out


async def sample_infra_telemetry(ctx: LoadContext) -> dict[str, Any]:
    snap: dict[str, Any] = {"ts": utc_now_iso(), "docker": sample_docker_stats(ctx.project_name)}
    engine = create_async_engine(ctx.pg_url, poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            rows = (
                await conn.execute(
                    text(
                        "SELECT COALESCE(state, 'unknown') AS st, count(*) AS cnt "
                        "FROM pg_stat_activity WHERE datname = current_database() GROUP BY st"
                    )
                )
            ).all()
            pg_states = {str(r[0]): int(r[1]) for r in rows}
            snap["pg_total_conns"] = sum(pg_states.values())
            snap["pg_states"] = pg_states
            q_counts = (
                await conn.execute(
                    text(
                        "SELECT delivery_state, count(*) FROM video_project_outbox_events GROUP BY delivery_state"
                    )
                )
            ).all()
            snap["outbox_status"] = {str(r[0]): int(r[1]) for r in q_counts}
            dl_cnt = (await conn.execute(text("SELECT count(*) FROM worker_dead_letters"))).scalar_one()
            snap["dead_letters"] = int(dl_cnt or 0)
            sse_cnt = (
                await conn.execute(
                    text("SELECT count(*) FROM tenant_sse_connections WHERE expires_at > NOW()")
                )
            ).scalar_one_or_none()
            snap["active_sse_leases"] = int(sse_cnt or 0)
    except Exception as exc:  # noqa: BLE001
        snap["pg_error"] = type(exc).__name__
    finally:
        await engine.dispose()

    def _redis_info() -> dict[str, Any]:
        rc = redis_client.Redis.from_url(ctx.redis_url, socket_connect_timeout=2, socket_timeout=2)
        try:
            info = rc.info("memory")
            clients = rc.info("clients")
            q_int = rc.llen("video_interactive")
            q_def = rc.llen("celery")
            q_bat = rc.llen("video_batch")
            return {
                "used_memory_mib": round(info.get("used_memory", 0) / (1024 * 1024), 2),
                "used_memory_rss_mib": round(info.get("used_memory_rss", 0) / (1024 * 1024), 2),
                "connected_clients": int(clients.get("connected_clients", 0)),
                "queue_video_interactive": int(q_int),
                "queue_celery": int(q_def),
                "queue_video_batch": int(q_bat),
            }
        finally:
            rc.close()

    try:
        snap["redis"] = await asyncio.to_thread(_redis_info)
    except Exception as exc:  # noqa: BLE001
        snap["redis_error"] = type(exc).__name__
    return snap


async def seed_tenants(
    ctx: LoadContext,
    *,
    count: int = 1,
    prefix: str = "load",
    initial_credits: int = 500000,
    daily_credits: int = 500000,
    monthly_credits: int = 5000000,
    max_concurrent_projects: int = 100,
    max_concurrent_shots: int = 20,
    max_batch_credits: int = 200000,
    single_run_credits: int = 20000,
    with_fake_credentials: bool = True,
) -> list[SeededTenant]:
    """Seed isolated tenants with products, confirmed facts, credits, MCP keys, and fake provider creds."""
    cipher = Fernet(ctx.encryption_key.encode("ascii"))
    engine = create_async_engine(ctx.pg_url, poolclass=NullPool)
    seeded: list[SeededTenant] = []
    try:
        async with engine.begin() as conn:
            for idx in range(count):
                tid = str(uuid.uuid4())
                uid = f"v2-{prefix}-u-{uuid.uuid4().hex[:12]}"
                subj = f"v2-{prefix}-sub-{idx}-{uuid.uuid4().hex[:8]}"
                email = f"{uid}@example.test"
                email_hash = _hmac_hex(ctx.identity_hash_key, "email", email)
                subj_hash = _hmac_hex(ctx.identity_hash_key, "subject", f"{ctx.ticket_issuer}\n{subj}")
                await conn.execute(
                    text(
                        "INSERT INTO tenants (id, kind, name, status, billing_account_id) "
                        "VALUES (:tid, 'organization', :name, 'active', :bid)"
                    ),
                    {"tid": tid, "name": f"V2 Load {prefix} {idx}", "bid": tid},
                )
                await conn.execute(
                    text(
                        "INSERT INTO identity_users (id, email_hash, is_active, status) "
                        "VALUES (:uid, :eh, true, 'active')"
                    ),
                    {"uid": uid, "eh": email_hash},
                )
                await conn.execute(
                    text(
                        "INSERT INTO external_identities (id, issuer, subject, subject_hash, user_id) "
                        "VALUES (:id, :iss, :sub, :sh, :uid)"
                    ),
                    {"id": str(uuid.uuid4()), "iss": ctx.ticket_issuer, "sub": subj, "sh": subj_hash, "uid": uid},
                )
                await conn.execute(
                    text(
                        "INSERT INTO tenant_memberships (id, tenant_id, user_id, role, status) "
                        "VALUES (:id, :tid, :uid, 'owner', 'active')"
                    ),
                    {"id": str(uuid.uuid4()), "tid": tid, "uid": uid},
                )
                await conn.execute(
                    text(
                        "INSERT INTO tenant_points_accounts (tenant_id, billing_account_id, synthetic_credit_limit, updated_at) "
                        "VALUES (:tid, :tid, :avail, NOW()) "
                        "ON CONFLICT (tenant_id) DO UPDATE SET synthetic_credit_limit = EXCLUDED.synthetic_credit_limit"
                    ),
                    {"tid": tid, "avail": initial_credits},
                )
                await conn.execute(
                    text(
                        "INSERT INTO tenant_quota_policies "
                        "(id, tenant_id, sequence, quota_timezone, daily_credit_limit, monthly_credit_limit, "
                        "single_run_credit_limit, batch_credit_limit, max_variants_per_batch, max_concurrent_projects, "
                        "max_concurrent_shots, source, updated_by, reason, created_at) "
                        "VALUES (:qid, :tid, 1, 'Asia/Shanghai', :daily, :monthly, :single, :batch, 20, :mp, :ms, 'manual_override', 'v2-load-seed', 'v2 load test', NOW())"
                    ),
                    {
                        "qid": str(uuid.uuid4()),
                        "tid": tid,
                        "daily": daily_credits,
                        "monthly": monthly_credits,
                        "single": single_run_credits,
                        "batch": max_batch_credits,
                        "mp": max_concurrent_projects,
                        "ms": max_concurrent_shots,
                    },
                )
                # Product source + snapshot + 2 confirmed facts
                ps_id = str(uuid.uuid4())
                snap_id = str(uuid.uuid4())
                await conn.execute(
                    text(
                        "INSERT INTO product_sources (id, tenant_id, source_type, retrieved_at, content_digest, raw_payload, parse_status) "
                        "VALUES (:id, :tid, 'manual', NOW(), :digest, CAST(:payload AS jsonb), 'parsed')"
                    ),
                    {
                        "id": ps_id,
                        "tid": tid,
                        "digest": hashlib.sha256(ps_id.encode()).hexdigest(),
                        "payload": json.dumps({"title": f"Synthetic Load Product {idx}", "brand": "SynthCo"}),
                    },
                )
                await conn.execute(
                    text(
                        "INSERT INTO product_snapshots "
                        "(id, source_id, title, description, category_path, images, price_amount, price_currency, canonical_digest, created_at) "
                        "VALUES (:id, :ps, :title, 'Synthetic load item', '[\"demo\"]'::jsonb, '[]'::jsonb, 29.99, 'USD', :cd, NOW())"
                    ),
                    {
                        "id": snap_id,
                        "ps": ps_id,
                        "title": f"Synthetic Load Product {idx}",
                        "cd": hashlib.sha256(snap_id.encode()).hexdigest(),
                    },
                )
                fact_ids: list[str] = []
                for f_idx, stmt_text in enumerate(
                    ("Ergonomic design for daily use", "Leak-proof travel seal verified")
                ):
                    fid = str(uuid.uuid4())
                    await conn.execute(
                        text(
                            "INSERT INTO product_facts "
                            "(id, snapshot_id, claim_type, claim, value, evidence_kind, evidence_locator, evidence_excerpt, confidence, status, updated_at, operation_key, operation_input_digest) "
                            "VALUES (:id, :snap, 'feature', :claim, CAST(:val_json AS jsonb), 'user_assertion', 'manual-form', :excerpt, 0.95, 'confirmed', NOW(), :ok, :od)"
                        ),
                        {
                            "id": fid,
                            "snap": snap_id,
                            "claim": f"feat_{f_idx}",
                            "val_json": json.dumps(stmt_text),
                            "excerpt": stmt_text,
                            "ok": f"load-fact-{fid[:12]}",
                            "od": hashlib.sha256(fid.encode()).hexdigest(),
                        },
                    )
                    fact_ids.append(fid)

                # Store MCP API key (hashed with REM_IDENTITY_HASH_KEY)
                raw_mcp_key = f"smcp_v2load_{uuid.uuid4().hex}"
                mcp_key_hash = hmac.new(ctx.identity_hash_key, raw_mcp_key.encode("utf-8"), hashlib.sha256).hexdigest()
                await conn.execute(
                    text(
                        "INSERT INTO mcp_api_keys "
                        "(id, key_id, key_hash, key_prefix, tenant_id, billing_account_id, created_by, purpose, scopes, read_only_cap, monthly_credit_budget, single_run_cap, source, created_at, updated_at) "
                        "VALUES (:id, :kid, :kh, :kp, :tid, :bid, :cb, 'internal_ops', CAST(:scopes AS jsonb), false, :mb, :sc, 'dev_fake_store', NOW(), NOW())"
                    ),
                    {
                        "id": str(uuid.uuid4()),
                        "kid": f"v2k-{uuid.uuid4().hex[:12]}",
                        "kh": mcp_key_hash,
                        "kp": raw_mcp_key[:12],
                        "tid": tid,
                        "bid": tid,
                        "cb": uid,
                        "scopes": json.dumps(["store.mcp", "desktop.commerce.read", "desktop.store"]),
                        "mb": monthly_credits,
                        "sc": single_run_credits,
                    },
                )

                if with_fake_credentials:
                    fake_base = "http://fake-provider:8090/fake-provider"
                    creds = [
                        ("openai", f"{fake_base}/v1", "fake-openai-key", "gpt-5.5"),
                        ("tokenhub", f"{fake_base}/v1", "fake-tokenhub-key", "pixverse-video-c1"),
                        ("tencent_vod_aigc", f"{fake_base}/tencent-vod", "123456:fakeid:fakekey", "OG:image2_high"),
                        ("tencent_mps", f"{fake_base}/tencent-mps", "fakeid:fakekey", "tts-l1-v3"),
                    ]
                    for pkey, base_url, secret_val, default_model in creds:
                        enc = cipher.encrypt(secret_val.encode("utf-8")).decode("ascii")
                        await conn.execute(
                            text(
                                "INSERT INTO provider_credentials "
                                "(tenant_id, provider_key, base_url, model, encrypted_api_key, key_last4, enabled, revision, created_at, updated_at) "
                                "VALUES (:tid, :pk, :url, :model, :enc, 'fake', true, 1, NOW(), NOW()) "
                                "ON CONFLICT (tenant_id, provider_key) DO UPDATE SET base_url = EXCLUDED.base_url, enabled = true"
                            ),
                            {"tid": tid, "pk": pkey, "url": base_url, "model": default_model, "enc": enc},
                        )

                seeded.append(
                    SeededTenant(
                        tenant_id=tid,
                        billing_account_id=tid,
                        user_id=uid,
                        subject=subj,
                        product_id=ps_id,
                        fact_ids=fact_ids,
                        mcp_api_key=raw_mcp_key,
                    )
                )
    finally:
        await engine.dispose()
    return seeded


def _merge_set_cookies(existing: dict[str, str], resp: httpx.Response) -> dict[str, str]:
    merged = dict(existing)
    for raw in resp.headers.get_list("set-cookie"):
        first = raw.split(";", 1)[0].strip()
        if "=" in first:
            k, v = first.split("=", 1)
            merged[k.strip()] = v.strip()
    return merged


async def create_web_session_via_http(client: httpx.AsyncClient, ctx: LoadContext, tenant: SeededTenant) -> tuple[str, str]:
    """Exchange a D13 launch ticket over HTTP (exercises single-IP auth rate limiting)."""
    ticket = mint_d13_ticket(
        secret=ctx.ticket_secret,
        issuer=ctx.ticket_issuer,
        audience=ctx.ticket_audience,
        subject=tenant.subject,
        acct_uuid=tenant.billing_account_id,
        role="owner",
        ttl_seconds=60,
    )
    https_origin = f"https://127.0.0.1:{ctx.web_url.rsplit(':', 1)[-1]}"
    resp = await client.post(
        f"{ctx.web_url}/api/v1/auth/exchange",
        json={"ticket": ticket},
        headers={
            "Origin": https_origin,
            "X-Forwarded-Proto": "https",
            "Content-Type": "application/json",
        },
    )
    if resp.status_code != 200:
        raise RuntimeError(f"auth/exchange failed: {resp.status_code} {resp.text[:200]}")
    jar = _merge_set_cookies({}, resp)
    cookie_header = "; ".join(f"{k}={v}" for k, v in jar.items())
    csrf_resp = await client.get(
        f"{ctx.web_url}/api/v1/auth/csrf",
        headers={
            "Cookie": cookie_header,
            "Origin": https_origin,
            "X-Forwarded-Proto": "https",
        },
    )
    if csrf_resp.status_code != 200:
        raise RuntimeError(f"auth/csrf failed: {csrf_resp.status_code} {csrf_resp.text[:200]}")
    csrf_token = str(csrf_resp.json().get("csrf_token", ""))
    jar = _merge_set_cookies(jar, csrf_resp)
    cookie_header = "; ".join(f"{k}={v}" for k, v in jar.items())
    return cookie_header, csrf_token


async def create_web_session(client: httpx.AsyncClient, ctx: LoadContext, tenant: SeededTenant) -> tuple[str, str]:
    """Seed a real server-side web_sessions row in disposable PG so single-IP load tests
    do not trip the anti-bruteforce /auth/exchange IP limiter during downstream capacity runs.
    All API requests still pass full Cookie + CSRF + session validation in the API container.
    """
    del client
    from app.domain.identity.web_session import (
        WEB_SESSION_COOKIE_NAME,
        derive_csrf_token,
        generate_csrf_salt,
        generate_raw_session_id,
        hash_web_session_id,
    )

    session_id = uuid.uuid4()
    raw_sid = generate_raw_session_id()
    sid_hash = hash_web_session_id(ctx.web_session_secret, raw_sid)
    csrf_salt = generate_csrf_salt()
    csrf_token = derive_csrf_token(ctx.web_session_secret, session_id=session_id, csrf_salt=csrf_salt)
    ip_hash = _hmac_hex(ctx.identity_hash_key, "ip", f"127.0.0.1:{tenant.user_id}")
    ua_hash = _hmac_hex(ctx.identity_hash_key, "ua", "v2-load-harness")
    engine = create_async_engine(ctx.pg_url, poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO web_sessions "
                    "(id, session_id_hash, user_id, current_tenant_id, csrf_salt, display_name, email_masked, "
                    "auth_method, ip_hash, ua_hash, created_at, last_seen_at, idle_expires_at, absolute_expires_at) "
                    "VALUES (:id, :sh, :uid, :tid, :cs, :dn, 'l***@example.test', 'launch_ticket', :ih, :uh, "
                    "NOW(), NOW(), NOW() + INTERVAL '8 hours', NOW() + INTERVAL '24 hours')"
                ),
                {
                    "id": str(session_id),
                    "sh": sid_hash,
                    "uid": tenant.user_id,
                    "tid": tenant.tenant_id,
                    "cs": csrf_salt,
                    "dn": f"Load {tenant.user_id[-6:]}",
                    "ih": ip_hash,
                    "uh": ua_hash,
                },
            )
    finally:
        await engine.dispose()
    return f"{WEB_SESSION_COOKIE_NAME}={raw_sid}", csrf_token


def _extract_error_code(resp: httpx.Response) -> str:
    try:
        data = resp.json()
        if isinstance(data, dict):
            return str(data.get("code") or data.get("error_code") or data.get("title") or resp.status_code)
    except ValueError:
        return f"HTTP_{resp.status_code}"
    return f"HTTP_{resp.status_code}"


def _auth_headers(cookie: str, csrf: str, ctx: LoadContext, *, idempotency: bool = False) -> dict[str, str]:
    https_origin = f"https://127.0.0.1:{ctx.web_url.rsplit(':', 1)[-1]}"
    h = {
        "Cookie": cookie,
        "Origin": https_origin,
        "X-Forwarded-Proto": "https",
        "X-CSRF-Token": csrf,
    }
    if idempotency:
        h["Idempotency-Key"] = f"v2-{uuid.uuid4().hex}"
    return h


async def run_login_browse(ctx: LoadContext, steps: list[int], requests_per_worker: int = 5) -> dict[str, Any]:
    tenants = await seed_tenants(ctx, count=10, prefix="lb")
    results: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=30.0, trust_env=False) as client:
        for conc in steps:
            latencies: list[float] = []
            statuses: Counter[str] = Counter()
            errors: Counter[str] = Counter()
            t0 = time.monotonic()

            async def _worker(
                wid: int,
                _lat: list[float] = latencies,
                _st: Counter[str] = statuses,
                _err: Counter[str] = errors,
            ) -> None:
                tenant = tenants[wid % len(tenants)]
                start_login = time.monotonic()
                try:
                    cookie, csrf = await create_web_session_via_http(client, ctx, tenant)
                    _lat.append((time.monotonic() - start_login) * 1000.0)
                    _st["200"] += 1
                except Exception as exc:  # noqa: BLE001
                    _lat.append((time.monotonic() - start_login) * 1000.0)
                    msg = str(exc)
                    if "429" in msg:
                        _st["429"] += 1
                        _err["AUTH_RATE_LIMITED"] += 1
                    else:
                        _st["ERR"] += 1
                        _err[type(exc).__name__] += 1
                    return
                headers = _auth_headers(cookie, csrf, ctx)
                paths = (
                    "/api/v1/auth/session",
                    "/api/v1/studio/products?limit=20",
                    "/api/v1/studio/video-projects?limit=20",
                    "/api/v1/studio/media-assets?limit=20",
                    "/api/v1/credits/balance",
                )
                for i in range(requests_per_worker):
                    p = paths[i % len(paths)]
                    s = time.monotonic()
                    try:
                        r = await client.get(f"{ctx.web_url}{p}", headers=headers)
                        _lat.append((time.monotonic() - s) * 1000.0)
                        _st[str(r.status_code)] += 1
                        if r.status_code >= 400:
                            _err[_extract_error_code(r)] += 1
                    except Exception as exc:  # noqa: BLE001
                        _lat.append((time.monotonic() - s) * 1000.0)
                        _st["ERR"] += 1
                        _err[type(exc).__name__] += 1

            await asyncio.gather(*(_worker(i) for i in range(conc)))
            dur = time.monotonic() - t0
            summary = summarize_latencies(
                scenario="login_browse",
                concurrency=conc,
                latencies_ms=latencies,
                status_counts=dict(statuses),
                error_codes=dict(errors),
                duration_seconds=dur,
            ).to_dict()
            summary["telemetry"] = await sample_infra_telemetry(ctx)
            results.append(summary)
    return {"scenario": "login_browse", "steps": results}


async def run_project_create(ctx: LoadContext, steps: list[int], per_worker: int = 3) -> dict[str, Any]:
    # Use multiple tenants so we measure backend capacity, not one tenant's 3-project cap.
    tenants = await seed_tenants(ctx, count=max(10, max(steps)), prefix="pc", max_concurrent_projects=50)
    results: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=30.0, trust_env=False) as client:
        sessions = [await create_web_session(client, ctx, t) for t in tenants]
        for conc in steps:
            latencies: list[float] = []
            statuses: Counter[str] = Counter()
            errors: Counter[str] = Counter()
            t0 = time.monotonic()

            async def _worker(
                wid: int,
                _conc: int = conc,
                _lat: list[float] = latencies,
                _st: Counter[str] = statuses,
                _err: Counter[str] = errors,
            ) -> None:
                tenant = tenants[wid % len(tenants)]
                cookie, csrf = sessions[wid % len(sessions)]
                for j in range(per_worker):
                    s = time.monotonic()
                    try:
                        r = await client.post(
                            f"{ctx.web_url}/api/v1/studio/video-projects",
                            headers=_auth_headers(cookie, csrf, ctx, idempotency=True),
                            json={
                                "title": f"Load Proj c{_conc}-w{wid}-{j}",
                                "product_id": tenant.product_id,
                                "target_duration_seconds": 15,
                                "aspect_ratio": "9:16",
                                "fast_mode": False,
                            },
                        )
                        _lat.append((time.monotonic() - s) * 1000.0)
                        _st[str(r.status_code)] += 1
                        if r.status_code >= 400:
                            _err[_extract_error_code(r)] += 1
                    except Exception as exc:  # noqa: BLE001
                        _lat.append((time.monotonic() - s) * 1000.0)
                        _st["ERR"] += 1
                        _err[type(exc).__name__] += 1

            await asyncio.gather(*(_worker(i) for i in range(conc)))
            dur = time.monotonic() - t0
            summary = summarize_latencies(
                scenario="project_create",
                concurrency=conc,
                latencies_ms=latencies,
                status_counts=dict(statuses),
                error_codes=dict(errors),
                duration_seconds=dur,
            ).to_dict()
            summary["telemetry"] = await sample_infra_telemetry(ctx)
            results.append(summary)
    return {"scenario": "project_create", "steps": results}


async def run_multishot_generate(ctx: LoadContext, steps: list[int]) -> dict[str, Any]:
    """Create multi-shot batch projects through Web Studio API and monitor Celery worker & fake provider drain."""
    tenants = await seed_tenants(ctx, count=max(4, max(steps)), prefix="ms", max_concurrent_projects=50)
    results: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=45.0, trust_env=False) as client:
        sessions = [await create_web_session(client, ctx, t) for t in tenants]
        # Snapshot fake-provider counters before scenario
        before_stats: dict[str, int] = {}
        try:
            br = await client.get(f"{ctx.fake_url}/stats")
            if br.status_code == 200:
                before_stats = dict(br.json().get("counters", {}))
        except httpx.HTTPError:
            pass
        for conc in steps:
            batch_ids: list[tuple[int, str]] = []
            latencies: list[float] = []
            statuses: Counter[str] = Counter()
            errors: Counter[str] = Counter()
            t0 = time.monotonic()

            async def _submit_one(
                idx: int,
                _conc: int = conc,
                _batch_ids: list[tuple[int, str]] = batch_ids,
                _lat: list[float] = latencies,
                _st: Counter[str] = statuses,
                _err: Counter[str] = errors,
            ) -> None:
                tenant = tenants[idx % len(tenants)]
                cookie, csrf = sessions[idx % len(sessions)]
                h = _auth_headers(cookie, csrf, ctx, idempotency=True)
                s = time.monotonic()
                try:
                    rp = await client.post(
                        f"{ctx.web_url}/api/v1/studio/batches",
                        headers=h,
                        json={
                            "product_id": tenant.product_id,
                            "title": f"MultiShot Batch c{_conc}-{idx}",
                            "target_duration_seconds": 15,
                            "quality_tier": "standard",
                            "variants": [
                                {
                                    "label": "v0",
                                    "hook": f"Hook A c{_conc}-{idx}",
                                    "selected_fact_ids": tenant.fact_ids[:1],
                                    "style": "clean",
                                    "aspect_ratio": "9:16",
                                },
                                {
                                    "label": "v1",
                                    "hook": f"Hook B c{_conc}-{idx}",
                                    "selected_fact_ids": tenant.fact_ids[:1],
                                    "style": "energetic",
                                    "aspect_ratio": "9:16",
                                },
                            ],
                            "auto_start": True,
                        },
                    )
                    _lat.append((time.monotonic() - s) * 1000.0)
                    _st[str(rp.status_code)] += 1
                    if rp.status_code not in (200, 201, 202):
                        _err[_extract_error_code(rp)] += 1
                        return
                    _batch_ids.append((idx % len(tenants), str(rp.json()["id"])))
                except Exception as exc:  # noqa: BLE001
                    _lat.append((time.monotonic() - s) * 1000.0)
                    _st["ERR"] += 1
                    _err[type(exc).__name__] += 1

            await asyncio.gather(*(_submit_one(i) for i in range(conc)))
            await asyncio.sleep(2.0)
            mid_tel = await sample_infra_telemetry(ctx)
            # Poll briefly (up to 25s) to observe worker drain & CPU/mem saturation
            poll_end = time.monotonic() + 25.0
            completed = 0
            while time.monotonic() < poll_end and completed < len(batch_ids):
                completed = 0
                for tidx, bid in batch_ids:
                    cookie, csrf = sessions[tidx]
                    r = await client.get(
                        f"{ctx.web_url}/api/v1/studio/batches/{bid}",
                        headers=_auth_headers(cookie, csrf, ctx),
                    )
                    if r.status_code == 200 and r.json().get("status") not in ("queued", "running", "pending"):
                        completed += 1
                if completed < len(batch_ids):
                    await asyncio.sleep(2.0)
            dur = time.monotonic() - t0
            end_tel = await sample_infra_telemetry(ctx)
            after_stats: dict[str, int] = {}
            try:
                ar = await client.get(f"{ctx.fake_url}/stats")
                if ar.status_code == 200:
                    after_stats = dict(ar.json().get("counters", {}))
            except httpx.HTTPError:
                pass
            provider_delta = {
                k: after_stats[k] - before_stats.get(k, 0)
                for k in sorted(after_stats)
                if after_stats[k] - before_stats.get(k, 0) > 0
            }
            before_stats = after_stats
            summary = summarize_latencies(
                scenario="multishot_generate",
                concurrency=conc,
                latencies_ms=latencies,
                status_counts=dict(statuses),
                error_codes=dict(errors),
                duration_seconds=dur,
            ).to_dict()
            summary["submitted_batches"] = len(batch_ids)
            summary["completed_within_window"] = completed
            summary["provider_hits_delta"] = provider_delta
            summary["telemetry_mid"] = mid_tel
            summary["telemetry_end"] = end_tel
            results.append(summary)
    return {"scenario": "multishot_generate", "steps": results}


async def run_sse_long_conn(ctx: LoadContext, steps: list[int], hold_seconds: float = 10.0) -> dict[str, Any]:
    """Open many concurrent SSE streams across tenants (each tenant allows 5 concurrent SSE by default)."""
    max_streams = max(steps)
    needed_tenants = max(1, (max_streams + 3) // 4)
    tenants = await seed_tenants(ctx, count=needed_tenants, prefix="sse")
    results: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=httpx.Timeout(connect=10.0, read=hold_seconds + 15.0, write=10.0, pool=10.0), trust_env=False) as client:
        sessions = [await create_web_session(client, ctx, t) for t in tenants]
        project_ids: list[str] = []
        for idx, tenant in enumerate(tenants):
            cookie, csrf = sessions[idx]
            rp = await client.post(
                f"{ctx.web_url}/api/v1/studio/video-projects",
                headers=_auth_headers(cookie, csrf, ctx, idempotency=True),
                json={
                    "title": f"SSE Target {idx}",
                    "product_id": tenant.product_id,
                    "target_duration_seconds": 15,
                    "aspect_ratio": "9:16",
                    "fast_mode": False,
                },
            )
            rp.raise_for_status()
            project_ids.append(str(rp.json()["id"]))

        for conc in steps:
            ttfb_ms: list[float] = []
            statuses: Counter[str] = Counter()
            errors: Counter[str] = Counter()
            events_seen = 0
            t0 = time.monotonic()

            async def _hold_stream(
                wid: int,
                _ttfb: list[float] = ttfb_ms,
                _st: Counter[str] = statuses,
                _err: Counter[str] = errors,
            ) -> int:
                tidx = wid % len(tenants)
                cookie, csrf = sessions[tidx]
                pid = project_ids[tidx]
                s = time.monotonic()
                got_first = False
                seen = 0
                try:
                    async with client.stream(
                        "GET",
                        f"{ctx.web_url}/api/v1/video-projects/{pid}/events/stream",
                        headers=_auth_headers(cookie, csrf, ctx),
                    ) as resp:
                        _st[str(resp.status_code)] += 1
                        if resp.status_code >= 400:
                            body = await resp.aread()
                            _err[f"HTTP_{resp.status_code}:{body[:40].decode(errors='ignore')}"] += 1
                            _ttfb.append((time.monotonic() - s) * 1000.0)
                            return 0
                        deadline = time.monotonic() + hold_seconds
                        async for line in resp.aiter_lines():
                            if not got_first:
                                _ttfb.append((time.monotonic() - s) * 1000.0)
                                got_first = True
                            if line.startswith(("data:", ":")):
                                seen += 1
                            if time.monotonic() >= deadline:
                                break
                        if not got_first:
                            _ttfb.append((time.monotonic() - s) * 1000.0)
                except Exception as exc:  # noqa: BLE001
                    _ttfb.append((time.monotonic() - s) * 1000.0)
                    _st["ERR"] += 1
                    _err[type(exc).__name__] += 1
                return seen

            tasks = [asyncio.create_task(_hold_stream(i)) for i in range(conc)]
            await asyncio.sleep(min(4.0, hold_seconds * 0.5))
            mid_tel = await sample_infra_telemetry(ctx)
            counts = await asyncio.gather(*tasks)
            events_seen = sum(counts)
            dur = time.monotonic() - t0
            summary = summarize_latencies(
                scenario="sse_long_conn",
                concurrency=conc,
                latencies_ms=ttfb_ms,
                status_counts=dict(statuses),
                error_codes=dict(errors),
                duration_seconds=dur,
            ).to_dict()
            summary["hold_seconds"] = hold_seconds
            summary["frames_seen"] = events_seen
            summary["telemetry_mid"] = mid_tel
            results.append(summary)
    return {"scenario": "sse_long_conn", "steps": results}


async def run_mixed_batch_single(ctx: LoadContext) -> dict[str, Any]:
    """Mix batch variant creation (`video_batch`) with single interactive projects (`video_interactive`)."""
    batch_tenant = (await seed_tenants(ctx, count=1, prefix="mb_b", max_concurrent_projects=50))[0]
    single_tenant = (await seed_tenants(ctx, count=1, prefix="mb_s", max_concurrent_projects=50))[0]
    async with httpx.AsyncClient(timeout=45.0, trust_env=False) as client:
        b_cookie, b_csrf = await create_web_session(client, ctx, batch_tenant)
        s_cookie, s_csrf = await create_web_session(client, ctx, single_tenant)

        batch_lat: list[float] = []
        single_lat: list[float] = []
        statuses: Counter[str] = Counter()
        errors: Counter[str] = Counter()
        t0 = time.monotonic()

        async def _submit_batch() -> None:
            s = time.monotonic()
            r = await client.post(
                f"{ctx.web_url}/api/v1/studio/batches",
                headers=_auth_headers(b_cookie, b_csrf, ctx, idempotency=True),
                json={
                    "product_id": batch_tenant.product_id,
                    "title": "Mixed Load Batch",
                    "target_duration_seconds": 15,
                    "quality_tier": "standard",
                    "variants": [
                        {
                            "label": f"v{i}",
                            "hook": f"Hook variant {i}",
                            "selected_fact_ids": batch_tenant.fact_ids[:1],
                            "style": "clean",
                            "aspect_ratio": "9:16",
                        }
                        for i in range(4)
                    ],
                    "auto_start": True,
                },
            )
            batch_lat.append((time.monotonic() - s) * 1000.0)
            statuses[f"batch:{r.status_code}"] += 1
            if r.status_code >= 400:
                errors[f"batch:{_extract_error_code(r)}"] += 1

        async def _submit_single(idx: int) -> None:
            await asyncio.sleep(idx * 0.25)
            s = time.monotonic()
            r = await client.post(
                f"{ctx.web_url}/api/v1/studio/video-projects",
                headers=_auth_headers(s_cookie, s_csrf, ctx, idempotency=True),
                json={
                    "title": f"Interactive Single {idx}",
                    "product_id": single_tenant.product_id,
                    "target_duration_seconds": 15,
                    "aspect_ratio": "9:16",
                    "fast_mode": True,
                },
            )
            single_lat.append((time.monotonic() - s) * 1000.0)
            statuses[f"single:{r.status_code}"] += 1
            if r.status_code >= 400:
                errors[f"single:{_extract_error_code(r)}"] += 1

        await asyncio.gather(_submit_batch(), *(_submit_single(i) for i in range(5)))
        mid_tel = await sample_infra_telemetry(ctx)
        await asyncio.sleep(3.0)
        end_tel = await sample_infra_telemetry(ctx)
        return {
            "scenario": "mixed_batch_single",
            "duration_seconds": round(time.monotonic() - t0, 3),
            "batch_p50_ms": round(percentile(batch_lat, 50), 2),
            "batch_p95_ms": round(percentile(batch_lat, 95), 2),
            "single_p50_ms": round(percentile(single_lat, 50), 2),
            "single_p95_ms": round(percentile(single_lat, 95), 2),
            "status_counts": dict(sorted(statuses.items())),
            "error_codes": dict(sorted(errors.items())),
            "telemetry_mid": mid_tel,
            "telemetry_end": end_tel,
        }


async def run_mcp_concurrent(ctx: LoadContext, steps: list[int], calls_per_worker: int = 3) -> dict[str, Any]:
    tenants = await seed_tenants(ctx, count=max(5, max(steps)), prefix="mcp")
    results: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=30.0, trust_env=False) as client:
        for conc in steps:
            latencies: list[float] = []
            statuses: Counter[str] = Counter()
            errors: Counter[str] = Counter()
            t0 = time.monotonic()

            async def _worker(
                wid: int,
                _lat: list[float] = latencies,
                _st: Counter[str] = statuses,
                _err: Counter[str] = errors,
            ) -> None:
                tenant = tenants[wid % len(tenants)]
                headers = {
                    "Authorization": f"Bearer {tenant.mcp_api_key}",
                    "X-Billing-Account": tenant.billing_account_id,
                    "Content-Type": "application/json",
                }
                for j in range(calls_per_worker):
                    method_name = "tools/list" if j % 2 == 0 else "tools/call"
                    if method_name == "tools/list":
                        body: dict[str, Any] = {"jsonrpc": "2.0", "id": j + 1, "method": "tools/list", "params": {}}
                    else:
                        body = {
                            "jsonrpc": "2.0",
                            "id": j + 1,
                            "method": "tools/call",
                            "params": {
                                "name": "sage_balance",
                                "arguments": {"billing_account_id": tenant.billing_account_id},
                            },
                        }
                    s = time.monotonic()
                    try:
                        r = await client.post(f"{ctx.mcp_url}/mcp/v1", headers=headers, json=body)
                        _lat.append((time.monotonic() - s) * 1000.0)
                        _st[str(r.status_code)] += 1
                        if r.status_code >= 400:
                            _err[_extract_error_code(r)] += 1
                    except Exception as exc:  # noqa: BLE001
                        _lat.append((time.monotonic() - s) * 1000.0)
                        _st["ERR"] += 1
                        _err[type(exc).__name__] += 1

            await asyncio.gather(*(_worker(i) for i in range(conc)))
            dur = time.monotonic() - t0
            summary = summarize_latencies(
                scenario="mcp_concurrent",
                concurrency=conc,
                latencies_ms=latencies,
                status_counts=dict(statuses),
                error_codes=dict(errors),
                duration_seconds=dur,
            ).to_dict()
            summary["telemetry"] = await sample_infra_telemetry(ctx)
            results.append(summary)
    return {"scenario": "mcp_concurrent", "steps": results}


async def run_project_list_n_plus_1(ctx: LoadContext, child_counts: list[int] | None = None) -> dict[str, Any]:
    """Quantify FU-W4-03 (N+1 queries in GET /api/v1/studio/video-projects)."""
    counts = child_counts or [0, 5, 10, 25, 50]
    engine = create_async_engine(ctx.pg_url, poolclass=NullPool)
    rows_out: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=30.0, trust_env=False) as client:
        try:
            for n_children in counts:
                tenant = (await seed_tenants(ctx, count=1, prefix=f"n1_{n_children}", max_concurrent_projects=200))[0]
                cookie, csrf = await create_web_session(client, ctx, tenant)
                headers = _auth_headers(cookie, csrf, ctx)
                # Create 1 parent + n_children derived rows directly in DB to keep setup fast
                parent_id = str(uuid.uuid4())
                async with engine.begin() as conn:
                    await conn.execute(
                        text(
                            "INSERT INTO video_projects "
                            "(id, tenant_id, fact_binding_mode, selected_fact_ids, excluded_fact_ids, title, scene_key, status, target_duration_seconds, brief, steps, revision, current_step_index, execution_attempt_no, latest_stream_event_seq, assembly_stale, review_stale, created_at, updated_at) "
                            "VALUES (:id, :tid, 'exempt', '[]'::jsonb, '[]'::jsonb, 'N+1 Parent', 'product_direct', 'draft', 15, '{}'::jsonb, '[]'::jsonb, 1, 0, 0, 0, false, false, NOW(), NOW())"
                        ),
                        {"id": parent_id, "tid": tenant.tenant_id},
                    )
                    for i in range(n_children):
                        cid = str(uuid.uuid4())
                        await conn.execute(
                            text(
                                "INSERT INTO video_projects "
                                "(id, tenant_id, parent_project_id, fact_binding_mode, selected_fact_ids, excluded_fact_ids, title, scene_key, status, target_duration_seconds, brief, steps, revision, current_step_index, execution_attempt_no, latest_stream_event_seq, assembly_stale, review_stale, created_at, updated_at) "
                                "VALUES (:id, :tid, :pid, 'exempt', '[]'::jsonb, '[]'::jsonb, :title, 'product_direct', 'draft', 15, '{}'::jsonb, '[]'::jsonb, 1, 0, 0, 0, false, false, NOW(), NOW())"
                            ),
                            {"id": cid, "tid": tenant.tenant_id, "pid": parent_id, "title": f"Child {i}"},
                        )

                # Measure exact SQL executions via pg_stat_database.tup_fetched / xact_commit & pg_stat_statements if available
                async with engine.connect() as conn:
                    has_pgss = bool(
                        (
                            await conn.execute(
                                text("SELECT count(*) FROM pg_extension WHERE extname = 'pg_stat_statements'")
                            )
                        ).scalar_one()
                    )
                    before_calls = int(
                        (
                            await conn.execute(
                                text(
                                    "SELECT COALESCE(sum(calls), 0) FROM pg_stat_statements"
                                    if has_pgss
                                    else "SELECT COALESCE(xact_commit + xact_rollback, 0) FROM pg_stat_database WHERE datname = current_database()"
                                )
                            )
                        ).scalar_one()
                    )
                    before_seq_reads = int(
                        (
                            await conn.execute(
                                text(
                                    "SELECT COALESCE(sum(seq_scan + idx_scan), 0) FROM pg_stat_user_tables "
                                    "WHERE relname IN ('video_projects', 'points_ledger_entries', 'video_project_shots')"
                                )
                            )
                        ).scalar_one()
                    )

                # Single request timing + scan delta
                s1 = time.monotonic()
                r1 = await client.get(
                    f"{ctx.web_url}/api/v1/studio/video-projects?limit=100",
                    headers=headers,
                )
                single_ms = (time.monotonic() - s1) * 1000.0
                r1.raise_for_status()
                returned_items = len(r1.json().get("items", []))

                async with engine.connect() as conn:
                    after_calls = int(
                        (
                            await conn.execute(
                                text(
                                    "SELECT COALESCE(sum(calls), 0) FROM pg_stat_statements"
                                    if has_pgss
                                    else "SELECT COALESCE(xact_commit + xact_rollback, 0) FROM pg_stat_database WHERE datname = current_database()"
                                )
                            )
                        ).scalar_one()
                    )
                    after_seq_reads = int(
                        (
                            await conn.execute(
                                text(
                                    "SELECT COALESCE(sum(seq_scan + idx_scan), 0) FROM pg_stat_user_tables "
                                    "WHERE relname IN ('video_projects', 'points_ledger_entries', 'video_project_shots')"
                                )
                            )
                        ).scalar_one()
                    )

                # Concurrent reader timing (5 and 10)
                conc_stats: dict[str, Any] = {}
                for conc in (1, 5, 10):
                    lats: list[float] = []
                    t0 = time.monotonic()

                    async def _get(_hdrs: dict[str, str] = headers, _lats: list[float] = lats) -> None:
                        st = time.monotonic()
                        resp = await client.get(f"{ctx.web_url}/api/v1/studio/video-projects?limit=100", headers=_hdrs)
                        _lats.append((time.monotonic() - st) * 1000.0)
                        if resp.status_code != 200:
                            raise RuntimeError(f"list returned {resp.status_code}")

                    await asyncio.gather(*(_get() for _ in range(conc)))
                    dur = max(time.monotonic() - t0, 1e-6)
                    conc_stats[f"c{conc}"] = {
                        "rps": round(conc / dur, 2),
                        "p50_ms": round(percentile(lats, 50), 2),
                        "p95_ms": round(percentile(lats, 95), 2),
                    }

                rows_out.append(
                    {
                        "child_projects": n_children,
                        "total_projects_returned": returned_items,
                        "single_request_ms": round(single_ms, 2),
                        "table_scans_delta": after_seq_reads - before_seq_reads,
                        "sql_calls_metric": "pg_stat_statements" if has_pgss else "pg_stat_database_xact",
                        "sql_calls_delta": after_calls - before_calls,
                        "concurrent": conc_stats,
                    }
                )
        finally:
            await engine.dispose()
    return {"scenario": "project_list_n_plus_1", "rows": rows_out}


async def run_browse_authenticated(ctx: LoadContext, steps: list[int], requests_per_worker: int = 8) -> dict[str, Any]:
    """Stepped-concurrency browsing load using pre-seeded valid web sessions."""
    tenants = await seed_tenants(ctx, count=10, prefix="br")
    results: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=30.0, trust_env=False) as client:
        sessions = [await create_web_session(client, ctx, t) for t in tenants]
        for conc in steps:
            latencies: list[float] = []
            statuses: Counter[str] = Counter()
            errors: Counter[str] = Counter()
            t0 = time.monotonic()

            async def _worker(
                wid: int,
                _lat: list[float] = latencies,
                _st: Counter[str] = statuses,
                _err: Counter[str] = errors,
            ) -> None:
                cookie, csrf = sessions[wid % len(sessions)]
                headers = _auth_headers(cookie, csrf, ctx)
                paths = (
                    "/api/v1/auth/session",
                    "/api/v1/studio/products?limit=20",
                    "/api/v1/studio/video-projects?limit=20",
                    "/api/v1/studio/media-assets?limit=20",
                    "/api/v1/credits/balance",
                )
                for i in range(requests_per_worker):
                    p = paths[i % len(paths)]
                    s = time.monotonic()
                    try:
                        r = await client.get(f"{ctx.web_url}{p}", headers=headers)
                        _lat.append((time.monotonic() - s) * 1000.0)
                        _st[str(r.status_code)] += 1
                        if r.status_code >= 400:
                            _err[_extract_error_code(r)] += 1
                    except Exception as exc:  # noqa: BLE001
                        _lat.append((time.monotonic() - s) * 1000.0)
                        _st["ERR"] += 1
                        _err[type(exc).__name__] += 1

            await asyncio.gather(*(_worker(i) for i in range(conc)))
            dur = time.monotonic() - t0
            summary = summarize_latencies(
                scenario="browse_authenticated",
                concurrency=conc,
                latencies_ms=latencies,
                status_counts=dict(statuses),
                error_codes=dict(errors),
                duration_seconds=dur,
            ).to_dict()
            summary["telemetry"] = await sample_infra_telemetry(ctx)
            results.append(summary)
    return {"scenario": "browse_authenticated", "steps": results}


async def run_all(args: argparse.Namespace) -> int:
    env = parse_env_file(Path(args.env_file))
    ctx = context_from_env(env, project_name=args.project_name)
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    selected = set(args.scenarios.split(",")) if args.scenarios != "all" else {
        "login_browse",
        "browse_authenticated",
        "project_create",
        "multishot_generate",
        "sse_long_conn",
        "mixed_batch_single",
        "mcp_concurrent",
        "project_list_n_plus_1",
    }

    report: dict[str, Any] = {"started_at": utc_now_iso(), "project": args.project_name, "scenarios": {}}
    if "login_browse" in selected:
        report["scenarios"]["login_browse"] = await run_login_browse(ctx, [10, 25, 50, 100])
    if "browse_authenticated" in selected:
        report["scenarios"]["browse_authenticated"] = await run_browse_authenticated(ctx, [10, 25, 50, 100, 150])
    if "project_create" in selected:
        report["scenarios"]["project_create"] = await run_project_create(ctx, [5, 15, 30, 50])
    if "multishot_generate" in selected:
        report["scenarios"]["multishot_generate"] = await run_multishot_generate(ctx, [2, 4, 8])
    if "sse_long_conn" in selected:
        report["scenarios"]["sse_long_conn"] = await run_sse_long_conn(ctx, [20, 50, 100], hold_seconds=8.0)
    if "mixed_batch_single" in selected:
        report["scenarios"]["mixed_batch_single"] = await run_mixed_batch_single(ctx)
    if "mcp_concurrent" in selected:
        report["scenarios"]["mcp_concurrent"] = await run_mcp_concurrent(ctx, [5, 15, 30, 50])
    if "project_list_n_plus_1" in selected:
        report["scenarios"]["project_list_n_plus_1"] = await run_project_list_n_plus_1(ctx)

    # Record fake-provider stats for outbound isolation proof
    async with httpx.AsyncClient(timeout=10.0, trust_env=False) as client:
        try:
            sr = await client.get(f"{ctx.fake_url}/stats")
            if sr.status_code == 200:
                report["fake_provider_stats"] = sr.json()
        except httpx.HTTPError as exc:
            report["fake_provider_stats_error"] = type(exc).__name__

    report["finished_at"] = utc_now_iso()
    write_json(out_dir / "scenarios-report.json", report)

    # Flat CSV summary of stepped scenarios
    csv_rows: list[dict[str, Any]] = []
    for name, data in report["scenarios"].items():
        for step in data.get("steps", []):
            csv_rows.append(
                {
                    "scenario": name,
                    "concurrency": step["concurrency"],
                    "total": step["total_requests"],
                    "ok": step["ok_requests"],
                    "errors": step["error_requests"],
                    "rps": step["rps"],
                    "p50_ms": step["p50_ms"],
                    "p95_ms": step["p95_ms"],
                    "p99_ms": step["p99_ms"],
                    "max_ms": step["max_ms"],
                }
            )
    write_csv(out_dir / "scenarios-summary.csv", csv_rows)
    print(json.dumps({"ok": True, "output_dir": str(out_dir), "scenarios": sorted(report["scenarios"].keys())}))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run W5-V2 local load scenarios.")
    parser.add_argument("--env-file", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--project-name", default="v2-load")
    parser.add_argument("--scenarios", default="all")
    args = parser.parse_args(argv)
    return asyncio.run(run_all(args))


if __name__ == "__main__":
    raise SystemExit(main())
