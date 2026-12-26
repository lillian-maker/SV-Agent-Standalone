import asyncio
import hashlib
from pathlib import Path
from uuid import uuid4

import httpx

from app.adapters.connectors.ssrf import (
    SourceFetchBlocked,
    SourceTooManyRedirects,
    SsrfGuard,
    open_public_stream,
)
from app.ports.media_intake import (
    DownloadedMedia,
    MediaIntakeRejected,
    MediaIntakeUnavailable,
)

_ALLOWED_MIME_TYPES = {
    "video/mp4": ".mp4",
    "video/quicktime": ".mov",
    "video/webm": ".webm",
    "application/octet-stream": ".mp4",
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
}

_STREAM_CHUNK_BYTES = 65536


class HttpMediaIntake:
    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        guard: SsrfGuard | None = None,
        max_bytes: int = 512 * 1024 * 1024,
        max_redirects: int = 3,
        total_timeout_seconds: float = 120.0,
        allow_private_urls: bool = False,
    ) -> None:
        self.client = client
        self.guard = guard or SsrfGuard()
        self.max_bytes = max_bytes
        self.max_redirects = max_redirects
        self.total_timeout_seconds = total_timeout_seconds
        self.allow_private_urls = allow_private_urls

    async def download(self, url: str, destination_dir: Path) -> DownloadedMedia:
        destination_dir.mkdir(parents=True, exist_ok=True)
        part_path = destination_dir / f".download-{uuid4().hex}.part"
        digest = hashlib.sha256()
        size = 0
        mime_type = ""
        try:
            async with asyncio.timeout(self.total_timeout_seconds):
                async with open_public_stream(
                    self.client,
                    self.guard,
                    url,
                    max_redirects=self.max_redirects,
                    timeout=httpx.Timeout(self.total_timeout_seconds, connect=10),
                    allow_private=self.allow_private_urls,
                    allow_custom_port=self.allow_private_urls,
                ) as (response, _validated):
                    if response.status_code >= 400:
                        raise MediaIntakeUnavailable(
                            f"Media download returned HTTP {response.status_code}."
                        )
                    mime_type = (
                        response.headers.get("content-type", "").split(";")[0].strip().lower()
                    )
                    suffix = _ALLOWED_MIME_TYPES.get(mime_type)
                    if suffix is None:
                        raise MediaIntakeRejected(
                            f"Media download returned unsupported content type {mime_type!r}."
                        )
                    with part_path.open("wb") as handle:
                        async for chunk in response.aiter_bytes(chunk_size=_STREAM_CHUNK_BYTES):
                            size += len(chunk)
                            if size > self.max_bytes:
                                raise MediaIntakeRejected(
                                    "Media download exceeded the configured size limit."
                                )
                            digest.update(chunk)
                            handle.write(chunk)
            if size == 0:
                raise MediaIntakeRejected("Media download was empty.")
            sha256 = digest.hexdigest()
            final_path = destination_dir / f"{sha256[:32]}{suffix}"
            part_path.replace(final_path)
            return DownloadedMedia(
                path=final_path,
                sha256=sha256,
                size_bytes=size,
                mime_type=mime_type,
            )
        except (SourceFetchBlocked, SourceTooManyRedirects) as exc:
            raise MediaIntakeRejected(f"Media URL blocked: {exc}") from exc
        except (TimeoutError, httpx.TimeoutException, httpx.RequestError) as exc:
            raise MediaIntakeUnavailable("Media download failed.") from exc
        finally:
            if part_path.exists():
                part_path.unlink(missing_ok=True)
