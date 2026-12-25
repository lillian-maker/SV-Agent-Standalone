import asyncio
import json
import threading
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import httpx
import pytest

from app.adapters.connectors.schema_org import (
    SchemaOrgProductConnector,
    SourceContentTypeUnsupported,
    SourceFetchTimeout,
    SourceHttpError,
    parse_schema_org_product,
)
from app.adapters.connectors.ssrf import (
    SourceTooManyRedirects,
    SsrfGuard,
    ValidatedPublicUrl,
)
from tests.fixtures.product_page import PRODUCT_HTML_FIXTURE


class StaticResolver:
    async def resolve(self, host: str) -> tuple[str, ...]:
        return ("93.184.216.34",) if host == "example.com" else ()


class MultiAddressResolver:
    async def resolve(self, _host: str) -> tuple[str, ...]:
        return ("93.184.216.34", "93.184.216.35")


def test_schema_org_parser_extracts_only_product_fields() -> None:
    product = parse_schema_org_product(PRODUCT_HTML_FIXTURE)

    assert product.title == "Pulse Mix"
    assert product.price_amount == Decimal("19.90")
    assert product.price_currency == "USD"
    assert "<script" not in product.description
    assert product.raw_payload == {
        "title": "Pulse Mix",
        "description": "Energy powder in a resealable pouch.",
        "category_path": ["Food", "Drink Mix"],
        "images": ["https://example.com/pulse.png"],
        "price_amount": "19.90",
        "price_currency": "USD",
    }


async def test_connector_pins_connection_to_validated_ip() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "93.184.216.34"
        assert request.url.path == "/product"
        assert request.headers["host"] == "example.com"
        assert request.extensions["sni_hostname"] == "example.com"
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text=PRODUCT_HTML_FIXTURE,
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        product = await SchemaOrgProductConnector(
            client,
            guard=SsrfGuard(StaticResolver()),
        ).fetch("https://example.com/product")

    assert product.title == "Pulse Mix"


async def test_connector_falls_back_across_validated_public_ips() -> None:
    attempted: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        attempted.append(str(request.url.host))
        if request.url.host == "93.184.216.34":
            raise httpx.ConnectError("first address unavailable", request=request)
        return httpx.Response(
            200,
            headers={"content-type": "text/html"},
            text=PRODUCT_HTML_FIXTURE,
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        product = await SchemaOrgProductConnector(
            client, guard=SsrfGuard(MultiAddressResolver())
        ).fetch("https://example.com/product")

    assert product.title == "Pulse Mix"
    assert attempted[:2] == ["93.184.216.34", "93.184.216.35"]


async def test_connector_drops_non_public_product_images() -> None:
    document = json.dumps(
        {
            "@type": "Product",
            "name": "Public image only",
            "image": [
                "https://example.com/public.png",
                "http://169.254.169.254/latest/meta-data",
                "https://user:secret@example.com/private.png",
                "https://example.com:444/wrong-port.png",
            ],
        }
    )

    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, headers={"content-type": "application/ld+json"}, text=document
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        product = await SchemaOrgProductConnector(
            client, guard=SsrfGuard(StaticResolver())
        ).fetch("https://example.com/product")

    assert product.images == ("https://example.com/public.png",)
    assert product.raw_payload["images"] == ["https://example.com/public.png"]


async def test_connector_rejects_content_type_prefix_collision() -> None:
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _request: httpx.Response(
                200,
                headers={"content-type": "application/jsonp"},
                text=PRODUCT_HTML_FIXTURE,
            )
        )
    ) as client:
        with pytest.raises(SourceContentTypeUnsupported):
            await SchemaOrgProductConnector(
                client, guard=SsrfGuard(StaticResolver())
            ).fetch("https://example.com/product")


async def test_connector_parses_direct_schema_org_json() -> None:
    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "application/json"},
            text=json.dumps(
                {
                    "@type": "Product",
                    "name": "Pulse Mix JSON",
                    "description": "Resealable pouch",
                }
            ),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        product = await SchemaOrgProductConnector(
            client, guard=SsrfGuard(StaticResolver())
        ).fetch("https://example.com/product.json")

    assert product.title == "Pulse Mix JSON"


async def test_connector_enforces_total_deadline() -> None:
    async def handler(_request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.1)
        return httpx.Response(200, headers={"content-type": "text/html"}, text="")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        connector = SchemaOrgProductConnector(
            client,
            guard=SsrfGuard(StaticResolver()),
            total_timeout_seconds=0.01,
        )
        with pytest.raises(SourceFetchTimeout):
            await connector.fetch("https://example.com/product")


async def test_connector_maps_http_failure_without_exposing_url() -> None:
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _request: httpx.Response(503))
    ) as client:
        connector = SchemaOrgProductConnector(client, guard=SsrfGuard(StaticResolver()))
        with pytest.raises(SourceHttpError) as failure:
            await connector.fetch("https://example.com/product")

    assert "example.com" not in str(failure.value)


class _LoopbackResolver:
    async def resolve(self, host: str) -> tuple[str, ...]:
        if host == "127.0.0.1":
            return ("127.0.0.1",)
        return ("93.184.216.34",)


class _LoopbackFixtureGuard(SsrfGuard):
    def __init__(self) -> None:
        super().__init__(resolver=_LoopbackResolver())

    async def validate(self, url: str, **kwargs: Any) -> ValidatedPublicUrl:
        kwargs["allow_private"] = True
        kwargs["allow_custom_port"] = True
        return await super().validate(url, **kwargs)


async def test_connector_imports_query_params_strips_tracking_and_follows_3_redirects() -> None:
    document = json.dumps(
        {
            "@type": "Product",
            "name": "Fixture Bottle",
            "image": [
                "https://cdn.example.com/img.png?width=800&v=2&utm_source=ig&gclid=dropme"
            ],
        }
    )

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, _format: str, *_args: object) -> None:
            return

        def do_GET(self) -> None:
            if self.path.startswith("/hop/"):
                step = int(self.path.split("/hop/", 1)[1].split("?", 1)[0])
                if step > 1:
                    self.send_response(301)
                    self.send_header("Location", f"/hop/{step - 1}?variant=blue&utm_medium=cpc")
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/ld+json")
                body = document.encode("utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/ld+json")
            body = document.encode("utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        async with httpx.AsyncClient(trust_env=False) as client:
            connector = SchemaOrgProductConnector(client, guard=_LoopbackFixtureGuard())
            direct = await connector.fetch(
                f"http://127.0.0.1:{port}/product?variant=blue&utm_source=x&fbclid=1"
            )
            assert direct.title == "Fixture Bottle"
            assert direct.images == ("https://cdn.example.com/img.png?width=800&v=2",)

            for hops in (1, 2, 3):
                # /hop/{hops+1} performs exactly `hops` redirects before 200
                product = await connector.fetch(
                    f"http://127.0.0.1:{port}/hop/{hops + 1}?variant=blue&utm_campaign=c"
                )
                assert product.title == "Fixture Bottle"

            with pytest.raises(SourceTooManyRedirects):
                await connector.fetch(f"http://127.0.0.1:{port}/hop/5?variant=blue")
    finally:
        server.shutdown()
        server.server_close()
