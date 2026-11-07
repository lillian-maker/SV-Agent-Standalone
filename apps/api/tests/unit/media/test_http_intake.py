import hashlib
from pathlib import Path

import httpx
import pytest

from app.adapters.media.http_intake import HttpMediaIntake
from app.ports.media_intake import MediaIntakeRejected, MediaIntakeUnavailable


async def test_downloads_streams_hashes_and_renames(tmp_path: Path) -> None:
    payload = b"fake-mp4-bytes"

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "video/mp4"}, content=payload)

    intake = HttpMediaIntake(httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    media = await intake.download("https://cdn.test/video.mp4", tmp_path)

    assert media.path.read_bytes() == payload
    assert media.sha256 == hashlib.sha256(payload).hexdigest()
    assert media.size_bytes == len(payload)
    assert media.mime_type == "video/mp4"
    assert media.path.suffix == ".mp4"
    assert media.path.parent == tmp_path


async def test_rejects_http_errors(tmp_path: Path) -> None:
    intake = HttpMediaIntake(
        httpx.AsyncClient(transport=httpx.MockTransport(lambda _request: httpx.Response(404)))
    )

    with pytest.raises(MediaIntakeUnavailable):
        await intake.download("https://cdn.test/missing.mp4", tmp_path)


async def test_downloads_images_for_image_steps(tmp_path: Path) -> None:
    payload = b"\x89PNG\r\n\x1a\nfake"
    intake = HttpMediaIntake(
        httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _request: httpx.Response(
                    200,
                    headers={"content-type": "image/png"},
                    content=payload,
                )
            )
        )
    )

    media = await intake.download("https://cdn.test/image.png", tmp_path)

    assert media.path.read_bytes() == payload
    assert media.mime_type == "image/png"
    assert media.path.suffix == ".png"


async def test_rejects_non_video_content(tmp_path: Path) -> None:
    intake = HttpMediaIntake(
        httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _request: httpx.Response(
                    200,
                    headers={"content-type": "text/html"},
                    content=b"<html></html>",
                )
            )
        )
    )

    with pytest.raises(MediaIntakeRejected):
        await intake.download("https://cdn.test/page", tmp_path)


async def test_rejects_oversized_downloads(tmp_path: Path) -> None:
    intake = HttpMediaIntake(
        httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _request: httpx.Response(
                    200,
                    headers={"content-type": "video/mp4"},
                    content=b"x" * 32,
                )
            )
        ),
        max_bytes=16,
    )

    with pytest.raises(MediaIntakeRejected):
        await intake.download("https://cdn.test/large.mp4", tmp_path)
