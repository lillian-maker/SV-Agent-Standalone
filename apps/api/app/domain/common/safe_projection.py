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
SENSITIVE_QUERY_KEYS: frozenset[str] = frozenset(
    {
        # Generic auth/signature parameters
        "access_token",
        "credential",
        "key",
        "sig",
        "signature",
        "token",
        # Tencent Cloud COS V5 presigned URL + STS
        "q-sign-algorithm",
        "q-ak",
        "q-sign-time",
        "q-key-time",
        "q-header-list",
        "q-url-param-list",
        "q-signature",
        "x-cos-security-token",
        # Alibaba Cloud OSS V1 + STS (V4 covered by x-oss- prefix)
        "ossaccesskeyid",
        "expires",
        "security-token",
        # Google Cloud Storage V2 (V4 covered by x-goog- prefix)
        "googleaccessid",
        # AWS S3 / S3-compatible SigV2 + STS (SigV4 covered by x-amz- prefix)
        "awsaccesskeyid",
        "securitytoken",
        "x-amz-credential",
        "x-amz-signature",
    }
)
SENSITIVE_QUERY_PREFIXES: tuple[str, ...] = (
    "x-amz-",
    "x-cos-",
    "x-goog-",
    "x-oss-",
)
_SENSITIVE_QUERY_KEYS = SENSITIVE_QUERY_KEYS


class UnsafeProjectionValueError(ValueError):
    """A projection value failed the shared sensitive-value screening."""


def is_sensitive_query_key(key: str) -> bool:
    """Return True when a query parameter name carries cloud signature or auth state."""
    normalized = key.strip().casefold()
    return normalized in SENSITIVE_QUERY_KEYS or normalized.startswith(SENSITIVE_QUERY_PREFIXES)


def assert_safe_projection_value(
    value: Any, *, message: str = "projection contains a sensitive value"
) -> None:
    """Recursively screen strings inside dicts/lists/tuples; raise on sensitive values."""
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(key, str):
                assert_safe_projection_value(key, message=message)
            assert_safe_projection_value(item, message=message)
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            assert_safe_projection_value(item, message=message)
        return
    if not isinstance(value, str):
        return
    lowered = value.casefold()
    if _ABSOLUTE_PATH.search(value) or "cookie:" in lowered or "set-cookie:" in lowered:
        raise UnsafeProjectionValueError(message)
    for raw_url in _URL.findall(value):
        parsed = urlsplit(raw_url)
        if parsed.username or parsed.password:
            raise UnsafeProjectionValueError(message)
        query_keys = {key for key, _ in parse_qsl(parsed.query, keep_blank_values=True)}
        if "=" in parsed.fragment:
            query_keys.update(
                key for key, _ in parse_qsl(parsed.fragment, keep_blank_values=True)
            )
        if any(is_sensitive_query_key(key) for key in query_keys):
            raise UnsafeProjectionValueError(message)
