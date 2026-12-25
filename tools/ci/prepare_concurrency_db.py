from __future__ import annotations

import asyncio
import os
import re
import sys

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import create_async_engine

SAFE_DB_NAME_RE = re.compile(r"^[A-Za-z0-9_]+$")


async def _ensure_database(url_str: str) -> str:
    parsed = make_url(url_str)
    db_name = parsed.database
    if not db_name or not SAFE_DB_NAME_RE.match(db_name):
        raise ValueError(f"Unsafe or missing database name in URL: {db_name!r}")

    admin_url = parsed.set(database="postgres").render_as_string(hide_password=False)
    engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as conn:
            exists = await conn.scalar(
                text("SELECT 1 FROM pg_database WHERE datname = :name"),
                {"name": db_name},
            )
            if not exists:
                await conn.execute(text(f'CREATE DATABASE "{db_name}"'))
                print(f"[prepare-concurrency-db] created database {db_name}")
            else:
                print(f"[prepare-concurrency-db] database already exists: {db_name}")
    finally:
        await engine.dispose()
    return db_name


def main() -> int:
    url_str = os.getenv("SV_CONCURRENCY_TEST_DATABASE_URL")
    if not url_str:
        print(
            "[prepare-concurrency-db] FAIL: SV_CONCURRENCY_TEST_DATABASE_URL is not set",
            file=sys.stderr,
        )
        return 1
    try:
        asyncio.run(_ensure_database(url_str))
    except (OSError, SQLAlchemyError, ValueError) as exc:
        print(f"[prepare-concurrency-db] FAIL: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
