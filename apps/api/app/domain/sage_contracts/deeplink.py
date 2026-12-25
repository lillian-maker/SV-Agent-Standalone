"""Pure, side-effect-free parser for `sage://` deeplinks (sage-deeplink-uri-v1)."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qsl, unquote

MAX_URI_LENGTH = 256
_ALLOWED_URI_RE = re.compile(r"^sage://store/access-plan\?code=AP-\d{8}-[A-Z0-9]{4,8}$")
_PLAN_CODE_RE = re.compile(r"^AP-\d{8}-[A-Z0-9]{4,8}$")
_FORBIDDEN_PREFIXES = (
    "sage://workflows/",
    "sage://store/workflows/",
    "sage://workflow/",
)
_BAD_PERCENT_RE = re.compile(r"%(?![0-9A-Fa-f]{2})")


def _reject(raw_uri: str, reason_code: str) -> dict[str, Any]:
    return {
        "accepted": False,
        "raw_uri": raw_uri[:2048],
        "reason_code": reason_code,
        "side_effects": "none",
    }


def parse_sage_deeplink(raw_uri: str) -> dict[str, Any]:
    """Validate a raw `sage://` URI with zero side effects.

    Returns either a `DeeplinkIntakeResult` dict or a `DeeplinkRejection` dict
    matching `docs/contracts/schemas/sage-deeplink-uri-v1.schema.json`.
    """
    if not isinstance(raw_uri, str) or not raw_uri:
        return _reject("", "malformed_uri")
    if len(raw_uri) > MAX_URI_LENGTH:
        return _reject(raw_uri, "uri_too_long")
    if any(ord(ch) <= 32 or ord(ch) == 127 for ch in raw_uri):
        return _reject(raw_uri, "malformed_uri")
    if "#" in raw_uri:
        return _reject(raw_uri, "malformed_uri")
    if _BAD_PERCENT_RE.search(raw_uri):
        return _reject(raw_uri, "malformed_uri")

    lowered = raw_uri.lower()
    if any(lowered.startswith(prefix) for prefix in _FORBIDDEN_PREFIXES):
        return _reject(raw_uri, "forbidden_legacy_workflows_route")

    if "://" not in raw_uri:
        return _reject(raw_uri, "malformed_uri")

    scheme, rest = raw_uri.split("://", 1)
    if not scheme:
        return _reject(raw_uri, "malformed_uri")
    if scheme != "sage":
        return _reject(raw_uri, "unsupported_scheme")

    if "?" in rest:
        authority_path, query_string = rest.split("?", 1)
    else:
        authority_path, query_string = rest, ""

    if "?" in query_string:
        return _reject(raw_uri, "malformed_uri")

    if "/" in authority_path:
        host, path_tail = authority_path.split("/", 1)
        path = f"/{path_tail}"
    else:
        host, path = authority_path, ""

    if host != "store":
        return _reject(raw_uri, "unsupported_host")
    if path != "/access-plan":
        return _reject(raw_uri, "unsupported_route")

    if not query_string:
        return _reject(raw_uri, "query_parameter_forbidden")

    pairs = parse_qsl(query_string, keep_blank_values=True, strict_parsing=False)
    if not pairs or len(pairs) != 1:
        return _reject(raw_uri, "query_parameter_forbidden")
    key, value = pairs[0]
    if key != "code":
        return _reject(raw_uri, "query_parameter_forbidden")

    # Reject percent-encoded tricks that alter the literal grammar
    if unquote(query_string) != query_string:
        return _reject(raw_uri, "plan_code_invalid")

    if not _PLAN_CODE_RE.fullmatch(value) or not _ALLOWED_URI_RE.fullmatch(raw_uri):
        return _reject(raw_uri, "plan_code_invalid")

    return {
        "accepted": True,
        "raw_uri": raw_uri,
        "plan_code": value,
        "length": len(raw_uri),
        "side_effects": "intake_ticket_only",
    }


def parse_store_access_plan_deeplink(raw_uri: str) -> dict[str, Any] | None:
    """Return a validated `StoreAccessPlanDeeplink` dict or None on rejection."""
    result = parse_sage_deeplink(raw_uri)
    if not result["accepted"]:
        return None
    return {
        "raw_uri": result["raw_uri"],
        "scheme": "sage",
        "host": "store",
        "path": "/access-plan",
        "query": {"code": result["plan_code"]},
    }
