from __future__ import annotations

import asyncio
import os
from pathlib import Path
from uuid import uuid4

import asyncpg
import pytest
from alembic import command
from alembic.config import Config

REPO_ROOT = Path(__file__).resolve().parents[5]
ALEMBIC_INI = REPO_ROOT / "apps" / "api" / "alembic.ini"


def _asyncpg_dsn(url: str) -> str:
    return url.replace("postgresql+asyncpg://", "postgresql://", 1)


def _alembic_config(db_url: str) -> Config:
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


def test_migration_0033_round_trip_and_constraints(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.settings import settings

    raw_url = os.environ.get("TEST_DATABASE_URL", "").strip()
    assert raw_url, "TEST_DATABASE_URL is required for migration round-trip test"
    mig_url = raw_url.rsplit("/", 1)[0] + "/rem_test_b1_mig"
    admin_dsn = _asyncpg_dsn(raw_url.rsplit("/", 1)[0] + "/postgres")
    mig_dsn = _asyncpg_dsn(mig_url)
    monkeypatch.setattr(settings, "database_url", mig_url)

    async def _recreate_db() -> None:
        conn = await asyncpg.connect(admin_dsn)
        try:
            await conn.execute("DROP DATABASE IF EXISTS rem_test_b1_mig WITH (FORCE)")
            await conn.execute("CREATE DATABASE rem_test_b1_mig")
        finally:
            await conn.close()

    async def _drop_db() -> None:
        conn = await asyncpg.connect(admin_dsn)
        try:
            await conn.execute("DROP DATABASE IF EXISTS rem_test_b1_mig WITH (FORCE)")
        finally:
            await conn.close()

    async def _list_tables() -> set[str]:
        conn = await asyncpg.connect(mig_dsn)
        try:
            rows = await conn.fetch(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
            )
            return {str(r["tablename"]) for r in rows}
        finally:
            await conn.close()

    async def _assert_constraints() -> None:
        conn = await asyncpg.connect(mig_dsn)
        try:
            tid = uuid4()
            uid = f"usr-mig-{uuid4().hex[:8]}"
            await conn.execute(
                "INSERT INTO tenants (id, kind, name, status) VALUES ($1, 'personal', 'Mig', 'active')",
                tid,
            )
            await conn.execute(
                "INSERT INTO identity_users (id, is_active, status) VALUES ($1, true, 'active')",
                uid,
            )
            with pytest.raises(asyncpg.CheckViolationError):
                await conn.execute(
                    """
                    INSERT INTO web_sessions (
                        id, session_id_hash, user_id, current_tenant_id,
                        csrf_salt, display_name, auth_method, ip_hash, ua_hash,
                        idle_expires_at, absolute_expires_at
                    ) VALUES (
                        $1, $2, $3, $4, $5, 'Test', 'oidc_pkce',
                        $6, $7, now() + interval '2 days', now() + interval '1 day'
                    )
                    """,
                    uuid4(),
                    "a" * 64,
                    uid,
                    tid,
                    "s" * 32,
                    "b" * 64,
                    "c" * 64,
                )
        finally:
            await conn.close()

    asyncio.run(_recreate_db())
    try:
        prev_env = os.environ.get("REM_DATABASE_URL")
        os.environ["REM_DATABASE_URL"] = mig_url
        try:
            cfg = _alembic_config(mig_url)
            command.upgrade(cfg, "0032_data_align_mcp_idempotency")
            command.upgrade(cfg, "head")
            tables = asyncio.run(_list_tables())
            assert "web_sessions" in tables
            assert "web_launch_ticket_redemptions" in tables
            asyncio.run(_assert_constraints())

            command.downgrade(cfg, "0032_data_align_mcp_idempotency")
            tables_after_down = asyncio.run(_list_tables())
            assert "web_sessions" not in tables_after_down
            assert "web_launch_ticket_redemptions" not in tables_after_down

            command.upgrade(cfg, "head")
            tables_after_up = asyncio.run(_list_tables())
            assert "web_sessions" in tables_after_up
            assert "web_launch_ticket_redemptions" in tables_after_up
        finally:
            if prev_env is None:
                os.environ.pop("REM_DATABASE_URL", None)
            else:
                os.environ["REM_DATABASE_URL"] = prev_env
    finally:
        asyncio.run(_drop_db())
