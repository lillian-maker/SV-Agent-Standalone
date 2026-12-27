import asyncio
import hashlib
import hmac
import logging
import time
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from pathlib import Path
from typing import IO
from urllib.parse import quote, urlencode
from uuid import uuid4

import httpx

from app.domain.common.product_identity import load_product_identity
from app.ports.object_store import ObjectStore, ObjectStoreError, StoredObject

_CHUNK_SIZE = 1024 * 1024
DEFAULT_PRESIGN_TTL_SECONDS = 900
DEFAULT_COS_PREFIX = load_product_identity().default_cos_prefix
LOGGER = logging.getLogger(__name__)


def _clean_relative_path(relative_path: str, root: Path) -> Path:
    normalized = relative_path.strip().lstrip("/")
    if not normalized:
        raise ValueError("relative_path must not be empty")
    resolved_root = root.resolve()
    candidate = (resolved_root / normalized).resolve()
    if not candidate.is_relative_to(resolved_root) or candidate == resolved_root:
        raise ValueError("relative_path must stay inside the storage root")
    return candidate


def _file_sha256_and_size(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(_CHUNK_SIZE), b""):
            size += len(chunk)
            digest.update(chunk)
    return digest.hexdigest(), size


class _HashingFileReader:
    """Async file reader that hashes and counts bytes as the body is consumed.

    httpx wraps an async iterable in a chunked stream, so callers must pass an
    explicit ``Content-Length`` (see ``CosHttpObjectStore.put_file``) to keep
    the request shape identical to a buffered upload. The digest and size are
    only meaningful once the reader has been consumed to EOF, which a
    successful response implies.
    """

    def __init__(self, path: Path) -> None:
        self._path = path
        self._handle = path.open("rb")
        self._digest = hashlib.sha256()
        self.size = 0

    async def __aiter__(self) -> AsyncIterator[bytes]:
        while True:
            chunk = await asyncio.to_thread(self._handle.read, _CHUNK_SIZE)
            if not chunk:
                return
            self.size += len(chunk)
            self._digest.update(chunk)
            yield chunk

    def close(self) -> None:
        self._handle.close()

    @property
    def sha256(self) -> str:
        return self._digest.hexdigest()



class LocalObjectStore:
    def __init__(self, root: Path) -> None:
        self._root = root.resolve()

    @property
    def root(self) -> Path:
        return self._root

    def target_path(self, relative_path: str) -> Path:
        """Resolved destination for ``relative_path`` (parent may not exist yet)."""
        return _clean_relative_path(relative_path, self._root)

    async def put_file(
        self,
        relative_path: str,
        source_path: Path,
        *,
        content_type: str = "application/octet-stream",
    ) -> StoredObject:
        target = _clean_relative_path(relative_path, self._root)
        resolved_source = source_path.resolve()

        def _copy() -> tuple[str, int]:
            target.parent.mkdir(parents=True, exist_ok=True)
            if resolved_source == target:
                return _file_sha256_and_size(target)
            # Hash while copying so the payload is read once, not twice.
            digest = hashlib.sha256()
            size = 0
            temp_path = target.parent / f".tmp-{uuid4().hex}"
            with resolved_source.open("rb") as source, temp_path.open("wb") as sink:
                for chunk in iter(lambda: source.read(_CHUNK_SIZE), b""):
                    sink.write(chunk)
                    size += len(chunk)
                    digest.update(chunk)
            temp_path.replace(target)
            return digest.hexdigest(), size

        sha256, size_bytes = await asyncio.to_thread(_copy)
        return StoredObject(
            key=str(target.relative_to(self._root)),
            sha256=sha256,
            size_bytes=size_bytes,
            content_type=content_type,
        )

    async def put_bytes(
        self,
        relative_path: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
    ) -> StoredObject:
        target = _clean_relative_path(relative_path, self._root)

        def _write() -> None:
            target.parent.mkdir(parents=True, exist_ok=True)
            temp_path = target.parent / f".tmp-{uuid4().hex}"
            temp_path.write_bytes(data)
            temp_path.replace(target)

        await asyncio.to_thread(_write)
        return StoredObject(
            key=str(target.relative_to(self._root)),
            sha256=hashlib.sha256(data).hexdigest(),
            size_bytes=len(data),
            content_type=content_type,
        )

    async def materialize(self, relative_path: str) -> Path | None:
        try:
            target = _clean_relative_path(relative_path, self._root)
        except ValueError:
            return None
        return target if target.is_file() else None

    def presign_get(
        self,
        relative_path: str,
        *,
        ttl_seconds: int | None = None,
    ) -> str | None:
        del relative_path, ttl_seconds
        return None


class CosHttpObjectStore:
    def __init__(
        self,
        *,
        bucket: str,
        region: str,
        secret_id: str,
        secret_key: str,
        prefix: str = DEFAULT_COS_PREFIX,
        legacy_read_prefixes: tuple[str, ...] = (),
        default_presign_ttl_seconds: int = DEFAULT_PRESIGN_TTL_SECONDS,
        endpoint_url: str = "",
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._bucket = bucket.strip()
        self._region = region.strip()
        self._secret_id = secret_id.strip()
        self._secret_key = secret_key.strip()
        self._prefix = prefix.strip().strip("/")
        self._legacy_read_prefixes = tuple(
            cleaned
            for item in legacy_read_prefixes
            if (cleaned := item.strip().strip("/")) and cleaned != self._prefix
        )
        self._default_presign_ttl_seconds = max(60, default_presign_ttl_seconds)
        self._endpoint_url = endpoint_url.strip().rstrip("/")
        self._client = client

    @property
    def host(self) -> str:
        if self._endpoint_url:
            from urllib.parse import urlsplit

            parsed = urlsplit(self._endpoint_url)
            if parsed.netloc:
                return parsed.netloc
        return f"{self._bucket}.cos.{self._region}.myqcloud.com"

    @property
    def base_url(self) -> str:
        if self._endpoint_url:
            return self._endpoint_url
        return f"https://{self.host}"

    @property
    def prefix(self) -> str:
        return self._prefix

    @property
    def legacy_read_prefixes(self) -> tuple[str, ...]:
        return self._legacy_read_prefixes

    def object_key(self, relative_path: str, *, raw_key: bool = False) -> str:
        cleaned = "/".join(
            part
            for part in relative_path.strip().lstrip("/").split("/")
            if part and part not in {".", ".."}
        )
        if not cleaned:
            raise ValueError("relative_path must not be empty")
        if raw_key or not self._prefix or cleaned.startswith(f"{self._prefix}/"):
            return cleaned
        return f"{self._prefix}/{cleaned}"

    def _sign(
        self,
        method: str,
        uri_path: str,
        *,
        ttl_seconds: int = 900,
        now: int | None = None,
    ) -> tuple[str, str]:
        current = int(time.time()) if now is None else now
        key_time = f"{current - 60};{current + max(60, ttl_seconds)}"
        sign_key = hmac.new(
            self._secret_key.encode("utf-8"),
            key_time.encode("ascii"),
            hashlib.sha1,
        ).hexdigest()
        http_string = f"{method.lower()}\n{uri_path}\n\nhost={self.host}\n"
        http_sha1 = hashlib.sha1(http_string.encode("utf-8")).hexdigest()
        string_to_sign = f"sha1\n{key_time}\n{http_sha1}\n"
        signature = hmac.new(
            sign_key.encode("ascii"),
            string_to_sign.encode("ascii"),
            hashlib.sha1,
        ).hexdigest()
        authorization = (
            "q-sign-algorithm=sha1"
            f"&q-ak={self._secret_id}"
            f"&q-sign-time={key_time}"
            f"&q-key-time={key_time}"
            "&q-header-list=host"
            "&q-url-param-list="
            f"&q-signature={signature}"
        )
        return authorization, key_time

    async def put_bytes(
        self,
        relative_path: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
        raw_key: bool = False,
    ) -> StoredObject:
        key = self.object_key(relative_path, raw_key=raw_key)
        uri_path = "/" + quote(key, safe="/-_.~")
        authorization, _ = self._sign("put", uri_path, ttl_seconds=900)
        headers = {
            "Host": self.host,
            "Authorization": authorization,
            "Content-Type": content_type,
        }
        url = f"{self.base_url}{uri_path}"
        if self._client is not None:
            response = await self._client.put(url, content=data, headers=headers)
        else:
            async with httpx.AsyncClient(timeout=180, trust_env=False) as client:
                response = await client.put(url, content=data, headers=headers)
        if response.status_code >= 400:
            raise ObjectStoreError(
                "COS_UPLOAD_FAILED",
                f"COS upload failed with HTTP {response.status_code}.",
            )
        return StoredObject(
            key=key,
            sha256=hashlib.sha256(data).hexdigest(),
            size_bytes=len(data),
            content_type=content_type,
        )

    async def put_file(
        self,
        relative_path: str,
        source_path: Path,
        *,
        content_type: str = "application/octet-stream",
        raw_key: bool = False,
    ) -> StoredObject:
        """Stream a file to COS without loading it into memory.

        The COS signature covers method, path and host only, so a streamed body
        is signed identically to a buffered one.
        """
        key = self.object_key(relative_path, raw_key=raw_key)
        uri_path = "/" + quote(key, safe="/-_.~")
        authorization, _ = self._sign("put", uri_path, ttl_seconds=900)
        size_bytes = await asyncio.to_thread(lambda: source_path.stat().st_size)
        headers = {
            "Host": self.host,
            "Authorization": authorization,
            "Content-Type": content_type,
            # Explicit length keeps the streamed PUT byte-identical in shape to
            # a buffered one (no Transfer-Encoding: chunked).
            "Content-Length": str(size_bytes),
        }
        url = f"{self.base_url}{uri_path}"
        reader = _HashingFileReader(source_path)
        try:
            if self._client is not None:
                response = await self._client.put(url, content=reader, headers=headers)
            else:
                async with httpx.AsyncClient(timeout=180, trust_env=False) as client:
                    response = await client.put(url, content=reader, headers=headers)
        finally:
            reader.close()
        if response.status_code >= 400:
            raise ObjectStoreError(
                "COS_UPLOAD_FAILED",
                f"COS upload failed with HTTP {response.status_code}.",
            )
        return StoredObject(
            key=key,
            sha256=reader.sha256,
            size_bytes=reader.size,
            content_type=content_type,
        )

    async def get_to_file(
        self,
        relative_path: str,
        destination: Path,
        *,
        raw_key: bool = False,
    ) -> StoredObject | None:
        """Stream an object to ``destination`` (temp file + atomic rename).

        Returns None for a missing object; the destination is left untouched in
        that case.
        """
        key = self.object_key(relative_path, raw_key=raw_key)
        candidate_keys = [key]
        if not raw_key and self._legacy_read_prefixes:
            cleaned = "/".join(
                part
                for part in relative_path.strip().lstrip("/").split("/")
                if part and part not in {".", ".."}
            )
            if cleaned:
                for legacy_prefix in self._legacy_read_prefixes:
                    legacy_key = (
                        cleaned
                        if cleaned.startswith(f"{legacy_prefix}/")
                        else f"{legacy_prefix}/{cleaned}"
                    )
                    if legacy_key not in candidate_keys:
                        candidate_keys.append(legacy_key)

        def _open_temp() -> tuple[Path, IO[bytes]]:
            destination.parent.mkdir(parents=True, exist_ok=True)
            temp_path = destination.parent / f".tmp-{uuid4().hex}"
            return temp_path, temp_path.open("wb")

        for candidate_key in candidate_keys:
            uri_path = "/" + quote(candidate_key, safe="/-_.~")
            authorization, _ = self._sign("get", uri_path, ttl_seconds=900)
            headers = {"Host": self.host, "Authorization": authorization}
            url = f"{self.base_url}{uri_path}"
            temp_path, handle = await asyncio.to_thread(_open_temp)
            digest = hashlib.sha256()
            size = 0
            committed = False
            try:
                async with AsyncExitStack() as stack:
                    if self._client is not None:
                        client = self._client
                    else:
                        client = await stack.enter_async_context(
                            httpx.AsyncClient(timeout=180, trust_env=False)
                        )
                    response = await stack.enter_async_context(
                        client.stream("GET", url, headers=headers)
                    )
                    if response.status_code == 404:
                        continue
                    if response.status_code >= 400:
                        raise ObjectStoreError(
                            "COS_DOWNLOAD_FAILED",
                            f"COS download failed with HTTP {response.status_code}.",
                        )
                    async for chunk in response.aiter_bytes(_CHUNK_SIZE):
                        await asyncio.to_thread(handle.write, chunk)
                        size += len(chunk)
                        digest.update(chunk)
                await asyncio.to_thread(handle.close)
                await asyncio.to_thread(temp_path.replace, destination)
                committed = True
            finally:
                if not committed:
                    await asyncio.to_thread(handle.close)
                    await asyncio.to_thread(temp_path.unlink, True)
            return StoredObject(
                key=candidate_key,
                sha256=digest.hexdigest(),
                size_bytes=size,
                content_type="application/octet-stream",
            )
        return None

    def presign_get(
        self,
        relative_path: str,
        *,
        ttl_seconds: int | None = None,
        raw_key: bool = False,
    ) -> str:
        effective_ttl = (
            self._default_presign_ttl_seconds if ttl_seconds is None else ttl_seconds
        )
        key = self.object_key(relative_path, raw_key=raw_key)
        uri_path = "/" + quote(key, safe="/-_.~")
        _, key_time = self._sign("get", uri_path, ttl_seconds=effective_ttl)
        sign_key = hmac.new(
            self._secret_key.encode("utf-8"),
            key_time.encode("ascii"),
            hashlib.sha1,
        ).hexdigest()
        http_string = f"get\n{uri_path}\n\nhost={self.host}\n"
        http_sha1 = hashlib.sha1(http_string.encode("utf-8")).hexdigest()
        string_to_sign = f"sha1\n{key_time}\n{http_sha1}\n"
        signature = hmac.new(
            sign_key.encode("ascii"),
            string_to_sign.encode("ascii"),
            hashlib.sha1,
        ).hexdigest()
        query = urlencode(
            {
                "q-sign-algorithm": "sha1",
                "q-ak": self._secret_id,
                "q-sign-time": key_time,
                "q-key-time": key_time,
                "q-header-list": "host",
                "q-url-param-list": "",
                "q-signature": signature,
            }
        )
        return f"{self.base_url}{uri_path}?{query}"

    def presign_put(
        self,
        relative_path: str,
        *,
        content_type: str,
        ttl_seconds: int | None = None,
        raw_key: bool = False,
    ) -> str:
        """Return a short-lived COS presigned PUT URL scoped to one key and content type."""
        effective_ttl = (
            self._default_presign_ttl_seconds if ttl_seconds is None else ttl_seconds
        )
        key = self.object_key(relative_path, raw_key=raw_key)
        uri_path = "/" + quote(key, safe="/-_.~")
        _, key_time = self._sign("put", uri_path, ttl_seconds=effective_ttl)
        sign_key = hmac.new(
            self._secret_key.encode("utf-8"),
            key_time.encode("ascii"),
            hashlib.sha1,
        ).hexdigest()
        lower_ct = content_type.strip().lower()
        http_string = f"put\n{uri_path}\n\ncontent-type={quote(lower_ct, safe='')}&host={self.host}\n"
        http_sha1 = hashlib.sha1(http_string.encode("utf-8")).hexdigest()
        string_to_sign = f"sha1\n{key_time}\n{http_sha1}\n"
        signature = hmac.new(
            sign_key.encode("ascii"),
            string_to_sign.encode("ascii"),
            hashlib.sha1,
        ).hexdigest()
        query = urlencode(
            {
                "q-sign-algorithm": "sha1",
                "q-ak": self._secret_id,
                "q-sign-time": key_time,
                "q-key-time": key_time,
                "q-header-list": "content-type;host",
                "q-url-param-list": "",
                "q-signature": signature,
            }
        )
        return f"{self.base_url}{uri_path}?{query}"

    async def check_health(self, *, timeout: float = 2.0) -> None:
        """Issue a signed HEAD / probe against the configured COS endpoint."""
        uri_path = "/"
        authorization, _ = self._sign("head", uri_path, ttl_seconds=60)
        headers = {"Host": self.host, "Authorization": authorization}
        url = f"{self.base_url}{uri_path}"
        try:
            if self._client is not None:
                response = await self._client.head(url, headers=headers, timeout=timeout)
            else:
                async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
                    response = await client.head(url, headers=headers)
        except httpx.HTTPError as exc:
            raise ObjectStoreError(
                "COS_UNAVAILABLE",
                "Object store health probe failed.",
            ) from exc
        if response.status_code in {401, 403} or response.status_code >= 500:
            raise ObjectStoreError(
                "COS_UNAVAILABLE",
                f"Object store health probe returned HTTP {response.status_code}.",
            )


class DualWriteObjectStore(ObjectStore):
    def __init__(
        self,
        root: Path,
        *,
        remote: CosHttpObjectStore | None = None,
    ) -> None:
        self._local = LocalObjectStore(root)
        self._remote = remote

    @property
    def remote_enabled(self) -> bool:
        return self._remote is not None

    @property
    def cos_host(self) -> str | None:
        return self._remote.host if self._remote is not None else None

    @property
    def cos_prefix(self) -> str:
        return self._remote.prefix if self._remote is not None else ""

    @property
    def legacy_read_prefixes(self) -> tuple[str, ...]:
        return self._remote.legacy_read_prefixes if self._remote is not None else ()

    async def put_file(
        self,
        relative_path: str,
        source_path: Path,
        *,
        content_type: str = "application/octet-stream",
    ) -> StoredObject:
        stored = await self._local.put_file(
            relative_path,
            source_path,
            content_type=content_type,
        )
        if self._remote is not None:
            await self._remote.put_file(
                stored.key,
                self._local.root / stored.key,
                content_type=content_type,
            )
        return stored

    async def put_bytes(
        self,
        relative_path: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
    ) -> StoredObject:
        stored = await self._local.put_bytes(
            relative_path,
            data,
            content_type=content_type,
        )
        if self._remote is not None:
            await self._remote.put_bytes(
                stored.key,
                data,
                content_type=content_type,
            )
        return stored

    async def materialize(self, relative_path: str) -> Path | None:
        local_path = await self._local.materialize(relative_path)
        if local_path is not None:
            return local_path
        if self._remote is None:
            return None
        try:
            destination = self._local.target_path(relative_path)
        except ValueError:
            return None
        try:
            stored = await self._remote.get_to_file(relative_path, destination)
        except ObjectStoreError as exc:
            LOGGER.warning(
                "object store materialize failed; storage_sync=local_only_degraded",
                extra={
                    "event": "object_store_materialize_failed",
                    "storage_sync": "local_only_degraded",
                    "relative_path": relative_path,
                    "error_code": exc.code,
                    "error_detail": str(exc)[:500],
                },
            )
            return None
        if stored is None:
            return None
        return destination

    def presign_get(
        self,
        relative_path: str,
        *,
        ttl_seconds: int | None = None,
    ) -> str | None:
        if self._remote is None:
            return None
        return self._remote.presign_get(relative_path, ttl_seconds=ttl_seconds)

    def presign_raw_key(
        self,
        raw_key: str,
        *,
        ttl_seconds: int | None = None,
    ) -> str | None:
        if self._remote is None:
            return None
        return self._remote.presign_get(
            raw_key,
            ttl_seconds=ttl_seconds,
            raw_key=True,
        )


def build_object_store(
    output_root: Path,
    *,
    bucket: str = "",
    region: str = "ap-singapore",
    secret_id: str = "",
    secret_key: str = "",
    prefix: str = DEFAULT_COS_PREFIX,
    legacy_read_prefixes: tuple[str, ...] = (),
    default_presign_ttl_seconds: int = DEFAULT_PRESIGN_TTL_SECONDS,
    endpoint_url: str = "",
    client: httpx.AsyncClient | None = None,
) -> DualWriteObjectStore:
    """Build the dual-write store.

    Pass a shared ``client`` to reuse one connection pool across operations;
    without it each COS call opens its own TLS connection.
    """
    remote: CosHttpObjectStore | None = None
    if bucket.strip() and region.strip() and secret_id.strip() and secret_key.strip():
        remote = CosHttpObjectStore(
            bucket=bucket,
            region=region,
            secret_id=secret_id,
            secret_key=secret_key,
            prefix=prefix,
            legacy_read_prefixes=legacy_read_prefixes,
            default_presign_ttl_seconds=default_presign_ttl_seconds,
            endpoint_url=endpoint_url,
            client=client,
        )
    return DualWriteObjectStore(output_root.resolve(), remote=remote)
