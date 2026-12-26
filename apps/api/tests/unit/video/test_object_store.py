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


async def test_cos_http_object_store_signs_uploads_and_downloads(tmp_path: Path) -> None:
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
        fetched_path = tmp_path / "fetched" / "final.mp4"
        fetched_stored = await cos.get_to_file("project-1/final.mp4", fetched_path)
        presigned = cos.presign_get("project-1/final.mp4", ttl_seconds=3600)

    assert stored.key == "sv-agent/prod/media/project-1/final.mp4"
    assert fetched_stored is not None
    assert fetched_path.read_bytes() == b"cos-video"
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


async def test_cos_put_file_streams_with_content_length_and_hashes(tmp_path: Path) -> None:
    """The streamed upload keeps the buffered PUT wire shape (no chunked body)
    and reports the real digest/size."""
    import hashlib

    received: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        received["content_length"] = request.headers.get("Content-Length")
        received["transfer_encoding"] = request.headers.get("Transfer-Encoding")
        received["body"] = request.read()
        return httpx.Response(200)

    payload = b"x" * (3 * 1024 * 1024 + 7)
    source = tmp_path / "source.mp4"
    source.write_bytes(payload)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        cos = CosHttpObjectStore(
            bucket="sv-agent-prod-1258252677",
            region="ap-singapore",
            secret_id="AKIDtest",
            secret_key="secret-key",
            client=client,
        )
        stored = await cos.put_file("project-3/final.mp4", source, content_type="video/mp4")

    assert received["body"] == payload
    assert received["content_length"] == str(len(payload))
    assert received["transfer_encoding"] is None
    assert stored.size_bytes == len(payload)
    assert stored.sha256 == hashlib.sha256(payload).hexdigest()


async def test_cos_get_to_file_streams_to_disk_and_leaves_no_temp(
    tmp_path: Path,
) -> None:
    import hashlib

    payload = b"y" * (2 * 1024 * 1024 + 3)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=payload)

    destination = tmp_path / "restored" / "clip.mp4"
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        cos = CosHttpObjectStore(
            bucket="sv-agent-prod-1258252677",
            region="ap-singapore",
            secret_id="AKIDtest",
            secret_key="secret-key",
            client=client,
        )
        stored = await cos.get_to_file("project-4/clip.mp4", destination)

    assert stored is not None
    assert stored.size_bytes == len(payload)
    assert stored.sha256 == hashlib.sha256(payload).hexdigest()
    assert destination.read_bytes() == payload
    assert list(destination.parent.glob(".tmp-*")) == []


async def test_cos_get_to_file_missing_object_leaves_no_temp_file(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404)

    destination = tmp_path / "missing" / "clip.mp4"
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        cos = CosHttpObjectStore(
            bucket="sv-agent-prod-1258252677",
            region="ap-singapore",
            secret_id="AKIDtest",
            secret_key="secret-key",
            client=client,
        )
        stored = await cos.get_to_file("project-5/clip.mp4", destination)

    assert stored is None
    assert not destination.exists()
    assert list(destination.parent.glob(".tmp-*")) == []


def test_presign_default_ttl_is_900_seconds_and_configurable(tmp_path: Path) -> None:
    from app.adapters.storage.object_store import build_object_store
    from app.settings import settings

    assert settings.cos_presign_ttl_seconds == 900
    assert settings.cos_motion_reference_presign_ttl_seconds == 900
    assert settings.cos_prefix == "product-video-workbench/media"
    assert settings.parsed_cos_legacy_read_prefixes() == ()

    cos = CosHttpObjectStore(
        bucket="demo-1250000000",
        region="ap-singapore",
        secret_id="AKIDtest",
        secret_key="secret-key",
    )
    signed = cos.presign_get("project-1/final.mp4")
    query = parse_qs(urlparse(signed).query)
    start_s, end_s = (int(part) for part in query["q-sign-time"][0].split(";"))
    assert end_s - start_s == 960  # (now - 60) to (now + 900)
    assert query["q-key-time"][0] == query["q-sign-time"][0]

    store = build_object_store(
        tmp_path,
        bucket="demo-1250000000",
        region="ap-singapore",
        secret_id="AKIDtest",
        secret_key="secret-key",
        default_presign_ttl_seconds=900,
    )
    dual_signed = store.presign_get("project-1/final.mp4")
    assert dual_signed is not None
    dual_query = parse_qs(urlparse(dual_signed).query)
    d_start, d_end = (int(part) for part in dual_query["q-sign-time"][0].split(";"))
    assert d_end - d_start == 960

    raw_signed = store.presign_raw_key("raw/motion.mp4")
    assert raw_signed is not None
    raw_query = parse_qs(urlparse(raw_signed).query)
    r_start, r_end = (int(part) for part in raw_query["q-sign-time"][0].split(";"))
    assert r_end - r_start == 960

    custom_store = build_object_store(
        tmp_path,
        bucket="demo-1250000000",
        region="ap-singapore",
        secret_id="AKIDtest",
        secret_key="secret-key",
        default_presign_ttl_seconds=1200,
    )
    custom_signed = custom_store.presign_get("project-1/final.mp4")
    assert custom_signed is not None
    c_start, c_end = (
        int(part) for part in parse_qs(urlparse(custom_signed).query)["q-sign-time"][0].split(";")
    )
    assert c_end - c_start == 1260
