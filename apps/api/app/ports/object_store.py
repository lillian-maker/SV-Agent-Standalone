from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True, slots=True)
class StoredObject:
    key: str
    sha256: str
    size_bytes: int
    content_type: str


class ObjectStoreError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class ObjectStore(Protocol):
    async def put_file(
        self,
        relative_path: str,
        source_path: Path,
        *,
        content_type: str = "application/octet-stream",
    ) -> StoredObject: ...

    async def put_bytes(
        self,
        relative_path: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
    ) -> StoredObject: ...

    async def materialize(self, relative_path: str) -> Path | None: ...

    def presign_get(
        self,
        relative_path: str,
        *,
        ttl_seconds: int | None = None,
    ) -> str | None: ...
