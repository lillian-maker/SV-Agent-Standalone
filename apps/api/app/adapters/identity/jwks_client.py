"""SSRF-guarded JWKS fetcher with TTL cache, single-flight lock, and cooldown refresh.

Does NOT use `PyJWKClient`. Fetches only from configured `jwks_uri`, uses
`SsrfGuard` + IP pinning + `sni_hostname`, disables redirects and proxy env
inheritance, and fails closed with `503 desktop-jwks-unavailable` on any error.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

from app.adapters.connectors.ssrf import SourceFetchBlocked, SsrfGuard
from app.domain.identity.errors import IdentityAuthError

_FORCE_REFRESH_COOLDOWN_SECONDS = 5.0
_MAX_JWKS_RESPONSE_BYTES = 256 * 1024


class JwksClient:
    def __init__(
        self,
        *,
        jwks_uri: str,
        cache_ttl_seconds: int = 300,
        timeout_seconds: float = 5.0,
        allow_private_urls: bool = False,
        ssrf_guard: SsrfGuard | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        cooldown_seconds: float = _FORCE_REFRESH_COOLDOWN_SECONDS,
    ) -> None:
        self._jwks_uri = jwks_uri.strip()
        self._cache_ttl_seconds = cache_ttl_seconds
        self._timeout_seconds = timeout_seconds
        self._allow_private_urls = allow_private_urls
        self._ssrf_guard = ssrf_guard or SsrfGuard()
        self._transport = transport
        self._cooldown_seconds = cooldown_seconds

        self._lock = asyncio.Lock()
        self._keys_by_kid: dict[str, dict[str, Any]] = {}
        self._cache_expires_at: float = 0.0
        self._last_force_refresh_at: float = -1e9

    def invalidate_cache(self) -> None:
        self._keys_by_kid = {}
        self._cache_expires_at = 0.0
        self._last_force_refresh_at = -1e9

    def _unavailable(self, detail: str) -> IdentityAuthError:
        return IdentityAuthError(
            status=503,
            code="desktop-jwks-unavailable",
            title="JWKS unavailable",
            detail=detail,
        )

    def _parse_jwks(self, response: httpx.Response) -> dict[str, dict[str, Any]]:
        if response.status_code != 200:
            raise self._unavailable(f"JWKS endpoint returned HTTP {response.status_code}.")
        if len(response.content) > _MAX_JWKS_RESPONSE_BYTES:
            raise self._unavailable("JWKS response exceeds maximum allowed size.")
        try:
            payload = response.json()
        except ValueError as exc:
            raise self._unavailable("JWKS response is not valid JSON.") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("keys"), list):
            raise self._unavailable("JWKS response is missing a valid keys array.")

        parsed: dict[str, dict[str, Any]] = {}
        for item in payload["keys"]:
            if not isinstance(item, dict):
                continue
            kid = item.get("kid")
            kty = item.get("kty")
            use = item.get("use")
            if not isinstance(kid, str) or not kid.strip():
                continue
            if kty not in {"RSA", "EC"}:
                continue
            if use is not None and use != "sig":
                continue
            parsed[kid.strip()] = dict(item)
        if not parsed:
            raise self._unavailable("JWKS response contains no usable signing keys.")
        return parsed

    async def _fetch_jwks_keys(self) -> dict[str, dict[str, Any]]:
        parsed_url = urlsplit(self._jwks_uri)
        if parsed_url.scheme not in {"http", "https"} or not parsed_url.hostname:
            raise self._unavailable("Configured JWKS URI is invalid.")

        timeout = httpx.Timeout(self._timeout_seconds)
        if self._transport is not None or self._allow_private_urls:
            async with httpx.AsyncClient(
                trust_env=False,
                follow_redirects=False,
                timeout=timeout,
                transport=self._transport,
            ) as client:
                try:
                    response = await client.get(self._jwks_uri)
                except httpx.HTTPError as exc:
                    raise self._unavailable("Failed to fetch JWKS.") from exc
            return self._parse_jwks(response)

        try:
            validated = await self._ssrf_guard.validate(self._jwks_uri)
        except SourceFetchBlocked as exc:
            raise self._unavailable("Configured JWKS URI is blocked by SSRF policy.") from exc

        last_exc: Exception | None = None
        async with httpx.AsyncClient(
            trust_env=False,
            follow_redirects=False,
            timeout=timeout,
        ) as client:
            for ip in validated.resolved_ips:
                pinned_netloc = f"[{ip}]:{validated.port}" if ":" in ip else f"{ip}:{validated.port}"
                pinned_url = urlunsplit(
                    (
                        parsed_url.scheme,
                        pinned_netloc,
                        parsed_url.path or "/",
                        parsed_url.query,
                        "",
                    )
                )
                host_header = (
                    validated.hostname
                    if (parsed_url.scheme == "https" and validated.port == 443)
                    or (parsed_url.scheme == "http" and validated.port == 80)
                    else f"{validated.hostname}:{validated.port}"
                )
                try:
                    response = await client.get(
                        pinned_url,
                        headers={"Host": host_header},
                        extensions={"sni_hostname": validated.hostname},
                    )
                    return self._parse_jwks(response)
                except IdentityAuthError:
                    raise
                except httpx.HTTPError as exc:
                    last_exc = exc
        raise self._unavailable("Failed to fetch JWKS from resolved addresses.") from last_exc

    async def get_jwk(self, kid: str) -> dict[str, Any]:
        now = time.monotonic()
        if now < self._cache_expires_at and kid in self._keys_by_kid:
            return dict(self._keys_by_kid[kid])

        async with self._lock:
            now = time.monotonic()
            if now < self._cache_expires_at and kid in self._keys_by_kid:
                return dict(self._keys_by_kid[kid])

            cache_expired = now >= self._cache_expires_at or not self._keys_by_kid
            cooldown_elapsed = (now - self._last_force_refresh_at) >= self._cooldown_seconds

            if cache_expired or cooldown_elapsed:
                if not cache_expired:
                    self._last_force_refresh_at = now
                try:
                    fetched = await self._fetch_jwks_keys()
                except IdentityAuthError:
                    # Fail closed on JWKS fetch failure (no stale cache fallback).
                    self._keys_by_kid = {}
                    self._cache_expires_at = 0.0
                    raise
                self._keys_by_kid = fetched
                self._cache_expires_at = time.monotonic() + self._cache_ttl_seconds

            match = self._keys_by_kid.get(kid)
            if match is None:
                raise IdentityAuthError(
                    status=401,
                    code="desktop-token-unknown-key",
                    title="Unknown signing key",
                    detail="No matching signing key was found in the JWKS.",
                )
            return dict(match)
