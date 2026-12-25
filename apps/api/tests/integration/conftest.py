import os
from collections.abc import AsyncIterator, Iterator
from decimal import Decimal
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.adapters.db.repositories import ProductRepository
from app.adapters.db.tenant_guard import tenant_scope
from app.domain.products.entities import ProductSnapshot, ProductSource, SourceType
from app.settings import settings

SYNTHETIC_TEST_TENANT_ID = UUID("11111111-1111-4111-8111-111111111111")


async def _ensure_synthetic_tenant(database_url: str) -> None:
    tmp_engine = create_async_engine(database_url)
    try:
        async with tmp_engine.begin() as conn:
            await conn.execute(
                text(
                    """
                    INSERT INTO tenants (id, kind, name, status)
                    VALUES (:tid, 'organization', 'Synthetic Test Tenant', 'active')
                    ON CONFLICT (id) DO NOTHING
                    """
                ),
                {"tid": SYNTHETIC_TEST_TENANT_ID},
            )
    finally:
        await tmp_engine.dispose()


@pytest.fixture(scope="session", autouse=True)
async def _seed_synthetic_test_tenant() -> None:
    """Seed the synthetic test tenant (never the legacy fallback UUID) in test DBs."""
    primary_url = os.environ.get("TEST_DATABASE_URL")
    if primary_url:
        await _ensure_synthetic_tenant(primary_url)
    conc_url = os.environ.get("SV_CONCURRENCY_TEST_DATABASE_URL")
    if conc_url and conc_url != primary_url:
        await _ensure_synthetic_tenant(conc_url)


@pytest.fixture(autouse=True)
def _bind_synthetic_test_tenant(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[None]:
    if request.node.get_closest_marker("no_test_tenant_scope") is not None:
        yield
        return
    monkeypatch.setattr(settings, "access_token_tenant_id", str(SYNTHETIC_TEST_TENANT_ID))
    monkeypatch.setattr(settings, "access_token_tenant_map", None)
    with tenant_scope(SYNTHETIC_TEST_TENANT_ID):
        yield


@pytest.fixture(scope="session")
def test_database_url() -> str:
    return os.environ["TEST_DATABASE_URL"]


@pytest.fixture(scope="session")
async def engine(test_database_url: str) -> AsyncIterator[AsyncEngine]:
    """One engine for the whole session.

    The schema is static while the suite runs (migrations happen before, tests
    only roll back transactions), so asyncpg prepared-statement caching on the
    pooled connections is safe and each test skips its engine handshake.
    """
    engine = create_async_engine(test_database_url)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
async def db_connection(engine: AsyncEngine) -> AsyncIterator[AsyncConnection]:
    connection = await engine.connect()
    transaction = await connection.begin()
    try:
        yield connection
    finally:
        await transaction.rollback()
        await connection.close()


@pytest.fixture
async def db_session(db_connection: AsyncConnection) -> AsyncIterator[AsyncSession]:
    session = async_sessionmaker(bind=db_connection, expire_on_commit=False)()
    try:
        yield session
    finally:
        await session.close()


@pytest.fixture
def product_repository(db_session: AsyncSession) -> ProductRepository:
    return ProductRepository(db_session)


@pytest.fixture
async def sample_snapshot(product_repository: ProductRepository) -> ProductSnapshot:
    await product_repository.add_source(
        ProductSource.create(
            id=UUID("00000000-0000-0000-0000-000000000101"),
            source_type=SourceType.MANUAL,
            raw_payload={"title": "Pulse Mix"},
        )
    )
    return ProductSnapshot.create(
        id=UUID("00000000-0000-0000-0000-000000000102"),
        source_id=UUID("00000000-0000-0000-0000-000000000101"),
        title="Pulse Mix",
        description="Energy powder",
        category_path=("Food", "Drink Mix"),
        images=("https://example.com/a.png",),
        price_amount=Decimal("19.90"),
        price_currency="USD",
    )
