import ipaddress
from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.connectors.ssrf import SsrfGuard
from app.adapters.db.session import get_db_session
from app.api.routes.product_imports import get_ssrf_guard
from app.main import create_app
from app.settings import settings
from tests.integration.conftest import SYNTHETIC_TEST_TENANT_ID

TEST_ACCESS_TOKEN = "test-access-token"
TEST_SETTINGS_WRITE_TOKEN = "test-settings-write-token"


@pytest.fixture
async def client(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[AsyncClient]:
    monkeypatch.setattr(settings, "environment", "test")
    monkeypatch.setattr(settings, "access_token", SecretStr(TEST_ACCESS_TOKEN))
    monkeypatch.setattr(settings, "access_token_previous", None)
    monkeypatch.setattr(settings, "access_token_tenant_id", str(SYNTHETIC_TEST_TENANT_ID))
    monkeypatch.setattr(settings, "access_token_tenant_map", None)
    if settings.settings_write_token is None:
        monkeypatch.setattr(settings, "settings_write_token", SecretStr(TEST_SETTINGS_WRITE_TOKEN))
    monkeypatch.setattr(settings, "settings_write_token_previous", None)
    app = create_app()
    request_session_factory = async_sessionmaker(
        bind=db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )

    async def override_session() -> AsyncIterator[AsyncSession]:
        async with request_session_factory() as request_session:
            yield request_session

    class StaticResolver:
        async def resolve(self, host: str) -> tuple[str, ...]:
            try:
                return (str(ipaddress.ip_address(host)),)
            except ValueError:
                pass
            return ("93.184.216.34",)

    app.dependency_overrides[get_db_session] = override_session
    app.dependency_overrides[get_ssrf_guard] = lambda: SsrfGuard(StaticResolver())
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"X-Access-Token": TEST_ACCESS_TOKEN},
    ) as api_client:
        yield api_client
