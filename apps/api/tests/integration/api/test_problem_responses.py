"""Framework-level error handlers return RFC 9457 problem responses.

Routes that do not catch their own SQLAlchemyError must still answer 503
DATABASE_UNAVAILABLE, and any unmapped exception must answer 500
INTERNAL_ERROR (problem+json with a request id) instead of the Starlette
default {"detail": "Internal Server Error"}.
"""

from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.exc import SQLAlchemyError


@pytest.fixture
def failing_list_products(monkeypatch: pytest.MonkeyPatch, request):
    exception = request.param

    class BrokenProductService:
        def __init__(self, session: object) -> None:
            pass

        async def list_products(self, *, limit: int | None = None) -> list[object]:
            raise exception

    monkeypatch.setattr(
        "app.api.routes.products.ProductService", BrokenProductService
    )
    return exception


@pytest.mark.parametrize(
    "failing_list_products",
    [SQLAlchemyError("connection reset"), RuntimeError("boom")],
    indirect=True,
)
async def test_unexpected_route_errors_answer_problem_responses(
    client: AsyncClient,
    failing_list_products: Exception,
) -> None:
    response = await client.get("/api/v1/products")

    assert response.status_code == 503 if isinstance(
        failing_list_products, SQLAlchemyError
    ) else response.status_code == 500
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    expected_code = (
        "DATABASE_UNAVAILABLE"
        if isinstance(failing_list_products, SQLAlchemyError)
        else "INTERNAL_ERROR"
    )
    assert body["code"] == expected_code
    assert body["status"] == response.status_code
    assert body["request_id"]
    assert body["detail"]
    assert body["type"].endswith(f"/problems/{expected_code.lower()}")


async def test_unmapped_exceptions_never_leak_internal_detail(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class BrokenProductService:
        def __init__(self, session: object) -> None:
            pass

        async def list_products(self, *, limit: int | None = None) -> list[object]:
            raise RuntimeError("secret internal table name")

    monkeypatch.setattr(
        "app.api.routes.products.ProductService", BrokenProductService
    )

    response = await client.get("/api/v1/products")

    body: dict[str, Any] = response.json()
    assert "secret internal table name" not in str(body)
    assert body["code"] == "INTERNAL_ERROR"
