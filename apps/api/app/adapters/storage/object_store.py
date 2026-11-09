import hashlib
import hmac
import shutil
import time
from pathlib import Path
from urllib.parse import quote, urlencode
from uuid import uuid4

import httpx

from app.ports.object_store import ObjectStore, ObjectStoreError, StoredObject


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
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            size += len(chunk)
            digest.update(chunk)
    return digest.hexdigest(), size


class LocalObjectStore:
    def __init__(self, root: Path) -> None:
        self._root = root.resolve()

    @property
    def root(self) -> Path:
        return self._root

    async def put_file(
        self,
        relative_path: str,
        source_path: Path,
        *,
        content_type: str = "application/octet-stream",
    ) -> StoredObject:
        target = _clean_relative_path(relative_path, self._root)
        target.parent.mkdir(parents=True, exist_ok=True)
        resolved_source = source_path.resolve()
        if resolved_source != target:
            temp_path = target.parent / f".tmp-{uuid4().hex}"
            shutil.copyfile(resolved_source, temp_path)
            temp_path.replace(target)
        sha256, size_bytes = _file_sha256_and_size(target)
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
        target.parent.mkdir(parents=True, exist_ok=True)
        temp_path = target.parent / f".tmp-{uuid4().hex}"
        temp_path.write_bytes(data)
        temp_path.replace(target)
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
        ttl_seconds: int = 86400,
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
        prefix: str = "sv-agent/prod/media",
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._bucket = bucket.strip()
        self._region = region.strip()
        self._secret_id = secret_id.strip()
        self._secret_key = secret_key.strip()
        self._prefix = prefix.strip().strip("/")
        self._client = client

    @property
    def host(self) -> str:
        return f"{self._bucket}.cos.{self._region}.myqcloud.com"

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
        url = f"https://{self.host}{uri_path}"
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
        return await self.put_bytes(
            relative_path,
            source_path.read_bytes(),
            content_type=content_type,
            raw_key=raw_key,
        )

    async def get_bytes(
        self,
        relative_path: str,
        *,
        raw_key: bool = False,
    ) -> bytes | None:
        key = self.object_key(relative_path, raw_key=raw_key)
        uri_path = "/" + quote(key, safe="/-_.~")
        authorization, _ = self._sign("get", uri_path, ttl_seconds=900)
        headers = {
            "Host": self.host,
            "Authorization": authorization,
        }
        url = f"https://{self.host}{uri_path}"
        if self._client is not None:
            response = await self._client.get(url, headers=headers)
        else:
            async with httpx.AsyncClient(timeout=180, trust_env=False) as client:
                response = await client.get(url, headers=headers)
        if response.status_code == 404:
            return None
        if response.status_code >= 400:
            raise ObjectStoreError(
                "COS_DOWNLOAD_FAILED",
                f"COS download failed with HTTP {response.status_code}.",
            )
        return response.content

    def presign_get(
        self,
        relative_path: str,
        *,
        ttl_seconds: int = 86400,
        raw_key: bool = False,
    ) -> str:
        key = self.object_key(relative_path, raw_key=raw_key)
        uri_path = "/" + quote(key, safe="/-_.~")
        _, key_time = self._sign("get", uri_path, ttl_seconds=ttl_seconds)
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
        return f"https://{self.host}{uri_path}?{query}"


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
            payload = await self._remote.get_bytes(relative_path)
        except ObjectStoreError:
            return None
        if payload is None:
            return None
        await self._local.put_bytes(relative_path, payload)
        return await self._local.materialize(relative_path)

    def presign_get(
        self,
        relative_path: str,
        *,
        ttl_seconds: int = 86400,
    ) -> str | None:
        if self._remote is None:
            return None
        return self._remote.presign_get(relative_path, ttl_seconds=ttl_seconds)

    def presign_raw_key(
        self,
        raw_key: str,
        *,
        ttl_seconds: int = 86400,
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
    prefix: str = "sv-agent/prod/media",
) -> DualWriteObjectStore:
    remote: CosHttpObjectStore | None = None
    if bucket.strip() and region.strip() and secret_id.strip() and secret_key.strip():
        remote = CosHttpObjectStore(
            bucket=bucket,
            region=region,
            secret_id=secret_id,
            secret_key=secret_key,
            prefix=prefix,
        )
    return DualWriteObjectStore(output_root.resolve(), remote=remote)
