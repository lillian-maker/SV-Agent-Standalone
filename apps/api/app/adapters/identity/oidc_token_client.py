"""SSRF-guarded OIDC Authorization Code + PKCE token exchange client (B1 / ADR 0018).

Uses `SsrfGuard` + IP pinning + `sni_hostname`, disables redirects and proxy env
inheritance, discards access/refresh tokens, and never logs tokens, codes, secrets,
or PKCE verifiers.
"""

from __future__ import annotations

import base64
from urllib.parse import urlsplit, urlunsplit

import httpx

from app.adapters.connectors.ssrf import SourceFetchBlocked, SsrfGuard
from app.domain.identity.errors import IdentityAuthError

_MAX_TOKEN_RESPONSE_BYTES = 256 * 1024


class WebOidcTokenClient:
    def __init__(
        self,
        *,
        token_endpoint: str,
        client_id: str,
        client_secret: str | None = None,
        public_client: bool = False,
        timeout_seconds: float = 5.0,
        allow_private_urls: bool = False,
        ssrf_guard: SsrfGuard | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._token_endpoint = token_endpoint.strip()
        self._client_id = client_id.strip()
        self._client_secret = client_secret
        self._public_client = public_client
        self._timeout_seconds = timeout_seconds
        self._allow_private_urls = allow_private_urls
        self._ssrf_guard = ssrf_guard or SsrfGuard()
        self._transport = transport

    def _upstream_unavailable(self, detail: str) -> IdentityAuthError:
        return IdentityAuthError(
            status=503,
            code="OIDC_UPSTREAM_UNAVAILABLE",
            title="Sign-in service unavailable",
            detail=detail,
        )

    def _exchange_failed(self, detail: str) -> IdentityAuthError:
        return IdentityAuthError(
            status=401,
            code="OIDC_CODE_EXCHANGE_FAILED",
            title="Authorization code exchange failed",
            detail=detail,
        )

    def _build_request_parts(
        self,
        *,
        code: str,
        redirect_uri: str,
        code_verifier: str,
    ) -> tuple[dict[str, str], dict[str, str]]:
        headers = {"Accept": "application/json"}
        form: dict[str, str] = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "code_verifier": code_verifier,
        }
        if self._public_client:
            form["client_id"] = self._client_id
        else:
            if not self._client_secret:
                raise self._upstream_unavailable(
                    "Confidential web OIDC client secret is not configured."
                )
            basic = base64.b64encode(
                f"{self._client_id}:{self._client_secret}".encode()
            ).decode("ascii")
            headers["Authorization"] = f"Basic {basic}"
            form["client_id"] = self._client_id
        return headers, form

    def _extract_id_token(self, response: httpx.Response) -> str:
        if response.status_code in {301, 302, 303, 307, 308}:
            raise self._upstream_unavailable("Token endpoint attempted a forbidden redirect.")
        if response.status_code >= 500:
            raise self._upstream_unavailable(
                f"Token endpoint returned HTTP {response.status_code}."
            )
        if response.status_code != 200:
            raise self._exchange_failed("Authorization code was rejected or already used.")
        if len(response.content) > _MAX_TOKEN_RESPONSE_BYTES:
            raise self._upstream_unavailable("Token endpoint response exceeds size limit.")
        try:
            payload = response.json()
        except ValueError as exc:
            raise self._upstream_unavailable("Token endpoint returned invalid JSON.") from exc
        if not isinstance(payload, dict):
            raise self._upstream_unavailable("Token endpoint response must be a JSON object.")
        id_token = payload.get("id_token")
        # Access token and refresh token are intentionally ignored and discarded immediately.
        if not isinstance(id_token, str) or not id_token.strip():
            raise self._exchange_failed("Token endpoint response did not include an ID token.")
        return id_token.strip()

    async def exchange_code_for_id_token(
        self,
        *,
        code: str,
        redirect_uri: str,
        code_verifier: str,
    ) -> str:
        parsed_url = urlsplit(self._token_endpoint)
        if parsed_url.scheme not in {"http", "https"} or not parsed_url.hostname:
            raise self._upstream_unavailable("Configured token endpoint URI is invalid.")

        headers, form = self._build_request_parts(
            code=code,
            redirect_uri=redirect_uri,
            code_verifier=code_verifier,
        )
        timeout = httpx.Timeout(self._timeout_seconds)

        if self._transport is not None or self._allow_private_urls:
            async with httpx.AsyncClient(
                trust_env=False,
                follow_redirects=False,
                timeout=timeout,
                transport=self._transport,
            ) as client:
                try:
                    response = await client.post(
                        self._token_endpoint,
                        data=form,
                        headers=headers,
                    )
                except httpx.HTTPError as exc:
                    raise self._upstream_unavailable("Failed to reach token endpoint.") from exc
            return self._extract_id_token(response)

        try:
            validated = await self._ssrf_guard.validate(self._token_endpoint)
        except SourceFetchBlocked as exc:
            raise self._upstream_unavailable(
                "Configured token endpoint is blocked by SSRF policy."
            ) from exc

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
                req_headers = {**headers, "Host": host_header}
                try:
                    response = await client.post(
                        pinned_url,
                        data=form,
                        headers=req_headers,
                        extensions={"sni_hostname": validated.hostname},
                    )
                    return self._extract_id_token(response)
                except IdentityAuthError:
                    raise
                except httpx.HTTPError as exc:
                    last_exc = exc
        raise self._upstream_unavailable(
            "Failed to reach token endpoint via resolved addresses."
        ) from last_exc
