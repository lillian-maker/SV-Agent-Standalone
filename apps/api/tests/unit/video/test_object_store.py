from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from app.adapters.storage.object_store import (
    CosHttpObjectStore,
    DualWriteObjectStore,
    LocalObjectStore,
)


async def test_local_object_store_writes_and_materializes(tmp_path: Path) -> None:
    store = LocalObjectStore(tmp_path)
    stored = await store.put_bytes(
        "project-1/final.mp4",
        b"video-bytes",
        content_type="video/mp4",
    )

    assert stored.key == "project-1/final.mp4"
    assert stored.size_bytes == 11
    resolved = await store.materialize("project-1/final.mp4")
    assert resolved == tmp_path / "project-1/final.mp4"
    assert resolved is not None and resolved.read_bytes() == b"video-bytes"


async def test_cos_http_object_store_signs_uploads_and_downloads() -> None:
    objects: dict[str, bytes] = {}
    auth_headers: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        auth_headers.append(request.headers.get("Authorization", ""))
        if request.method == "PUT":
            objects[request.url.path] = request.content
            return httpx.Response(200, headers={"ETag": '"etag-1"'})
        if request.method == "GET":
            payload = objects.get(request.url.path)
            if payload is None:
                return httpx.Response(404)
            return httpx.Response(
                200,
                content=payload,
                headers={"Content-Type": "video/mp4"},
            )
        return httpx.Response(405)

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        cos = CosHttpObjectStore(
            bucket="sv-agent-prod-1258252677",
            region="ap-singapore",
            secret_id="AKIDtest",
            secret_key="secret-key",
            prefix="sv-agent/prod/media",
            client=client,
        )
        stored = await cos.put_bytes(
            "project-1/final.mp4",
            b"cos-video",
            content_type="video/mp4",
        )
        fetched = await cos.get_bytes("project-1/final.mp4")
        presigned = cos.presign_get("project-1/final.mp4", ttl_seconds=3600)

    assert stored.key == "sv-agent/prod/media/project-1/final.mp4"
    assert fetched == b"cos-video"
    assert any("q-sign-algorithm=sha1" in header for header in auth_headers)
    parsed = urlparse(presigned)
    assert parsed.netloc == "sv-agent-prod-1258252677.cos.ap-singapore.myqcloud.com"
    query = parse_qs(parsed.query)
    assert query["q-ak"] == ["AKIDtest"]
    assert "q-signature" in query


async def test_dual_write_store_restores_missing_local_file_from_cos(
    tmp_path: Path,
) -> None:
    objects: dict[str, bytes] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "PUT":
            objects[request.url.path] = request.content
            return httpx.Response(200)
        if request.method == "GET":
            payload = objects.get(request.url.path)
            return (
                httpx.Response(200, content=payload) if payload is not None else httpx.Response(404)
            )
        return httpx.Response(405)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        remote = CosHttpObjectStore(
            bucket="sv-agent-prod-1258252677",
            region="ap-singapore",
            secret_id="AKIDtest",
            secret_key="secret-key",
            prefix="sv-agent/prod/media",
            client=client,
        )
        store = DualWriteObjectStore(tmp_path, remote=remote)
        local_file = tmp_path / "project-2/final.mp4"
        local_file.parent.mkdir(parents=True, exist_ok=True)
        local_file.write_bytes(b"restorable-mp4")

        await store.put_file(
            "project-2/final.mp4",
            local_file,
            content_type="video/mp4",
        )
        local_file.unlink()
        assert not local_file.exists()

        restored = await store.materialize("project-2/final.mp4")

    assert restored == local_file
    assert local_file.read_bytes() == b"restorable-mp4"


async def test_local_object_store_rejects_path_traversal(tmp_path: Path) -> None:
    store = LocalObjectStore(tmp_path)
    with pytest.raises(ValueError, match="relative"):
        await store.put_bytes(
            "../escaped.mp4",
            b"bad",
            content_type="video/mp4",
        )
