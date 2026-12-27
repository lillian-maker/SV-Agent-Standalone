"""Shared MCP domain constants (zero in-memory business state; PostgreSQL is authoritative)."""

from __future__ import annotations

from datetime import timedelta

IDEMPOTENCY_WINDOW = timedelta(hours=24)
DEFAULT_APPEAL_WINDOW = timedelta(hours=72)
