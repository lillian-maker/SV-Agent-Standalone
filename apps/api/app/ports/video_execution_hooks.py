"""Pure ports for execution cancellation checks and monotonic stream events (seam for B3)."""

from __future__ import annotations

from typing import Any, Protocol
from uuid import UUID


class CancellationCheck(Protocol):
    async def is_cancelled(
        self,
        project_id: UUID,
        *,
        shot_id: UUID | None = None,
    ) -> bool: ...


class StreamEventWriter(Protocol):
    async def append(
        self,
        project_id: UUID,
        event_type: str,
        payload: dict[str, Any],
    ) -> int: ...
