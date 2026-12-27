"""Opaque base64url keyset cursor encoding for Studio list endpoints (B3 / ADR 0021)."""

from __future__ import annotations

import base64
import json
from typing import Any


class StudioCursorInvalidError(ValueError):
    code = "CURSOR_INVALID"


def encode_cursor(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_cursor(cursor: str) -> dict[str, Any]:
    cleaned = cursor.strip()
    if not cleaned or len(cleaned) > 256:
        raise StudioCursorInvalidError("Pagination cursor is invalid.")
    pad = "=" * (-len(cleaned) % 4)
    try:
        decoded = base64.urlsafe_b64decode((cleaned + pad).encode("ascii"))
        parsed = json.loads(decoded.decode("utf-8"))
    except Exception as exc:
        raise StudioCursorInvalidError("Pagination cursor is invalid.") from exc
    if not isinstance(parsed, dict):
        raise StudioCursorInvalidError("Pagination cursor payload must be an object.")
    return parsed
