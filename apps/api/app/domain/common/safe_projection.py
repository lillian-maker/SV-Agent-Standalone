"""Shared fail-closed screening for values that reach a response projection.

Rejects absolute filesystem paths, cookie headers and URLs whose query string
carries credential-bearing keys. The comparison projection builders (creative
comparison lab and the reviewed performance package) share one implementation
so a new sensitive pattern cannot drift apart between copies.
"""

import re
from typing import Any
from urllib.parse import parse_qsl, urlsplit

_ABSOLUTE_PATH = re.compile(r"(?:^|\s)(?:/(?:Users|private|tmp|var|home)/|[A-Za-z]:[\\/])")
_URL = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_SENSITIVE_QUERY_KEYS = {
    "access_token",
    "credential",
    "key",
    "signature",
    "sig",
    "token",
    "x-amz-credential",
    "x-amz-signature",
}


class UnsafeProjectionValueError(ValueError):
    """A projection value failed the shared sensitive-value screening."""


def assert_safe_projection_value(
    value: Any, *, message: str = "projection contains a sensitive value"
) -> None:
    """Recursively screen strings inside dicts/lists; raise on sensitive values."""
    if isinstance(value, dict):
        for item in value.values():
            assert_safe_projection_value(item, message=message)
        return
    if isinstance(value, list):
        for item in value:
            assert_safe_projection_value(item, message=message)
        return
    if not isinstance(value, str):
        return
    lowered = value.casefold()
    if _ABSOLUTE_PATH.search(value) or "cookie:" in lowered or "set-cookie:" in lowered:
        raise UnsafeProjectionValueError(message)
    for raw_url in _URL.findall(value):
        query_keys = {key.casefold() for key, _ in parse_qsl(urlsplit(raw_url).query)}
        if query_keys.intersection(_SENSITIVE_QUERY_KEYS) or any(
            key.startswith("x-amz-") for key in query_keys
        ):
            raise UnsafeProjectionValueError(message)
