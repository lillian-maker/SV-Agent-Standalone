"""Deterministic clock helper for fixed-window rate-limit tests (W3-FIX1b)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from app.application import studio_limits


def pin_studio_rate_limit_clock(
    monkeypatch: pytest.MonkeyPatch,
    fixed_now: datetime | None = None,
) -> datetime:
    """Pin `studio_limits.datetime` so all rate-limit checks share one 60s window."""
    target = (
        fixed_now.astimezone(UTC)
        if fixed_now is not None
        else datetime.now(UTC).replace(second=30, microsecond=0)
    )

    class _PinnedDateTime(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return target if tz is None else target.astimezone(tz)

        @classmethod
        def fromtimestamp(cls, timestamp: float, tz: Any = None) -> datetime:
            return datetime.fromtimestamp(timestamp, tz=tz)

    monkeypatch.setattr(studio_limits, "datetime", _PinnedDateTime)
    return target
