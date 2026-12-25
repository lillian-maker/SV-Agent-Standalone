from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.session import get_db_session
from app.api import health
from app.main import create_app


async def test_readiness_reports_postgres_available(db_session: AsyncSession) -> None:
    app = create_app()

    async def override_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_db_session] = override_session
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/health/ready")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["request_id"]
    assert response.headers["x-request-id"] == body["request_id"]


async def test_readiness_reports_dependency_failure() -> None:
    app = create_app()

    class FailingSession:
        async def execute(self, _statement: object) -> None:
            raise SQLAlchemyError("database unavailable")

    async def override_session() -> AsyncIterator[FailingSession]:
        yield FailingSession()

    app.dependency_overrides[get_db_session] = override_session
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/health/ready")

    assert response.status_code == 503
    assert response.headers["content-type"] == "application/problem+json"
    body = response.json()
    assert body["code"] == "DEPENDENCY_UNAVAILABLE"
    assert body["request_id"]
    assert response.headers["x-request-id"] == body["request_id"]


async def test_readiness_reports_missing_provider_key(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(health.settings, "script_provider", "openai_compatible")

    class NoRouteCredentials:
        async def resolve_route(self, _route: object) -> list[object]:
            return []

    monkeypatch.setattr(
        health, "build_provider_credential_service", lambda _session: NoRouteCredentials()
    )
    app = create_app()

    async def override_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_db_session] = override_session
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/health/ready")

    assert response.status_code == 503
    assert response.json()["code"] == "PROVIDER_MISCONFIGURED"


async def test_readiness_reports_blank_provider_key(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(health.settings, "script_provider", "openai_compatible")

    class NoRouteCredentials:
        async def resolve_route(self, _route: object) -> list[object]:
            return []

    monkeypatch.setattr(
        health, "build_provider_credential_service", lambda _session: NoRouteCredentials()
    )
    app = create_app()

    async def override_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_db_session] = override_session
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/health/ready")

    assert response.status_code == 503
    assert response.json()["code"] == "PROVIDER_MISCONFIGURED"
