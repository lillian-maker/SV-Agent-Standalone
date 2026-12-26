from httpx import ASGITransport, AsyncClient

from app.main import create_app


async def test_liveness_reports_service_identity() -> None:
    transport = ASGITransport(app=create_app())
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/health/live")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["service"] == "product-video-workbench-api"
    assert body["request_id"]
    assert response.headers["x-request-id"] == body["request_id"]
