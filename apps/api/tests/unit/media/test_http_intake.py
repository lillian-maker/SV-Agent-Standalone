import hashlib
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest

from app.adapters.connectors.ssrf import SsrfGuard
from app.adapters.media.http_intake import HttpMediaIntake
from app.ports.media_intake import MediaIntakeRejected, MediaIntakeUnavailable


class StaticResolver:
    async def resolve(self, host: str) -> tuple[str, ...]:
        if host == "169.254.169.254":
            return ("169.254.169.254",)
        if host == "127.0.0.1":
            return ("127.0.0.1",)
        return ("93.184.216.34",)


class CountingByteStream(httpx.AsyncByteStream):
    def __init__(self, chunk_size: int, total_chunks: int) -> None:
        self.chunk_size = chunk_size
        self.total_chunks = total_chunks
        self.bytes_yielded = 0

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for _ in range(self.total_chunks):
            self.bytes_yielded += self.chunk_size
            yield b"x" * self.chunk_size


def _intake(handler: object, **kwargs: object) -> HttpMediaIntake:
    return HttpMediaIntake(
        httpx.AsyncClient(transport=httpx.MockTransport(handler)),  # type: ignore[arg-type]
        guard=SsrfGuard(StaticResolver()),
        **kwargs,  # type: ignore[arg-type]
    )


async def test_downloads_streams_hashes_and_renames(tmp_path: Path) -> None:
    payload = b"fake-mp4-bytes"

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "video/mp4"}, content=payload)

    media = await _intake(handler).download("https://cdn.test/video.mp4", tmp_path)

    assert media.path.read_bytes() == payload
    assert media.sha256 == hashlib.sha256(payload).hexdigest()
    assert media.size_bytes == len(payload)
    assert media.mime_type == "video/mp4"
    assert media.path.suffix == ".mp4"
    assert media.path.parent == tmp_path


async def test_rejects_http_errors(tmp_path: Path) -> None:
    with pytest.raises(MediaIntakeUnavailable):
        await _intake(lambda _request: httpx.Response(404)).download(
            "https://cdn.test/missing.mp4", tmp_path
        )


async def test_downloads_images_for_image_steps(tmp_path: Path) -> None:
    payload = b"\x89PNG\r\n\x1a\nfake"
    media = await _intake(
        lambda _request: httpx.Response(
            200,
            headers={"content-type": "image/png"},
            content=payload,
        )
    ).download("https://cdn.test/image.png", tmp_path)

    assert media.path.read_bytes() == payload
    assert media.mime_type == "image/png"
    assert media.path.suffix == ".png"


async def test_rejects_non_video_content(tmp_path: Path) -> None:
    with pytest.raises(MediaIntakeRejected):
        await _intake(
            lambda _request: httpx.Response(
                200,
                headers={"content-type": "text/html"},
                content=b"<html></html>",
            )
        ).download("https://cdn.test/page", tmp_path)


async def test_rejects_oversized_downloads_without_reading_entire_stream(tmp_path: Path) -> None:
    chunk_size = 65536
    max_bytes = 128 * 1024
    stream = CountingByteStream(chunk_size=chunk_size, total_chunks=100)

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "video/mp4"}, stream=stream)

    with pytest.raises(MediaIntakeRejected, match="size limit"):
        await _intake(handler, max_bytes=max_bytes).download(
            "https://cdn.test/large.mp4", tmp_path
        )

    assert stream.bytes_yielded <= max_bytes + chunk_size


async def test_blocks_redirect_to_metadata_without_second_connection(tmp_path: Path) -> None:
    connections: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        connections.append(f"{request.url.host}{request.url.path}")
        if request.url.path == "/video.mp4":
            return httpx.Response(
                302,
                headers={"Location": "http://169.254.169.254/latest/meta-data/"},
            )
        raise AssertionError("Redirect to metadata IP must never connect")

    with pytest.raises(MediaIntakeRejected, match="blocked"):
        await _intake(handler).download("https://cdn.test/video.mp4", tmp_path)

    assert connections == ["93.184.216.34/video.mp4"]


async def test_blocks_https_downgrade_redirect(tmp_path: Path) -> None:
    connections: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        connections.append(str(request.url))
        return httpx.Response(
            302,
            headers={"Location": "http://cdn.test/video.mp4"},
        )

    with pytest.raises(MediaIntakeRejected, match="downgrade"):
        await _intake(handler).download("https://cdn.test/start.mp4", tmp_path)

    assert len(connections) == 1
