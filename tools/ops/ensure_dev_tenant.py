"""Idempotently ensure the configured development/E2E tenant row exists.

Used only by local/E2E compose migrate commands; does not reference the fixed
legacy backfill UUID.
"""

from __future__ import annotations

import asyncio
import os
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool


async def ensure_tenant(database_url: str, tenant_id: UUID, *, name: str) -> None:
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    """
                    INSERT INTO tenants (id, kind, name, status)
                    VALUES (:tid, 'organization', :name, 'active')
                    ON CONFLICT (id) DO NOTHING
                    """
                ),
                {"tid": str(tenant_id), "name": name},
            )
    finally:
        await engine.dispose()


def main() -> int:
    database_url = os.environ.get("REM_DATABASE_URL", "").strip()
    raw_tenant_id = os.environ.get("REM_ACCESS_TOKEN_TENANT_ID", "").strip()
    if not database_url:
        raise SystemExit("REM_DATABASE_URL is required.")
    if not raw_tenant_id:
        raise SystemExit("REM_ACCESS_TOKEN_TENANT_ID is required.")
    tenant_id = UUID(raw_tenant_id)
    asyncio.run(ensure_tenant(database_url, tenant_id, name="Local Development Workspace"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
