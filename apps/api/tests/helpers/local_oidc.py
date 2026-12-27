"""Runtime-generated local OIDC issuer helper for tests (zero static keys)."""

from __future__ import annotations

import base64
import json
import time
import uuid
from typing import Any

import httpx
import jwt
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa
from jwt.algorithms import ECAlgorithm, RSAAlgorithm

from app.adapters.identity.jwks_client import JwksClient

TEST_ISSUER = "https://auth.example.test/oidc"
TEST_AUDIENCE = "sv-agent-test-aud"
TEST_CLIENT_ID = "sv-agent-desktop"
ALL_DESKTOP_SCOPES = "desktop.commerce.read desktop.store desktop.governance.write"


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


class LocalTestOidcIssuer:
    """Ephemeral test OIDC issuer supporting RS256/384/512, ES256/384/512 & rotation."""

    def __init__(
        self,
        *,
        issuer: str = TEST_ISSUER,
        audience: str = TEST_AUDIENCE,
        jwks_uri: str = "https://auth.example.test/.well-known/jwks.json",
    ) -> None:
        self.issuer = issuer
        self.audience = audience
        self.jwks_uri = jwks_uri

        self.rsa_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.rsa_kid = f"rsa-{uuid.uuid4().hex[:8]}"

        self.rsa_rotated_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.rsa_rotated_kid = f"rsa-rot-{uuid.uuid4().hex[:8]}"

        self.ec256_key = ec.generate_private_key(ec.SECP256R1())
        self.ec256_kid = f"ec256-{uuid.uuid4().hex[:8]}"

        self.ec384_key = ec.generate_private_key(ec.SECP384R1())
        self.ec384_kid = f"ec384-{uuid.uuid4().hex[:8]}"

        self.ec521_key = ec.generate_private_key(ec.SECP521R1())
        self.ec521_kid = f"ec521-{uuid.uuid4().hex[:8]}"

        self.ed25519_key = ed25519.Ed25519PrivateKey.generate()
        self.wrong_rsa_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

        self._active_jwks: list[dict[str, Any]] = [
            self._rsa_jwk(self.rsa_key, self.rsa_kid),
            self._ec_jwk(self.ec256_key, self.ec256_kid, "P-256"),
            self._ec_jwk(self.ec384_key, self.ec384_kid, "P-384"),
            self._ec_jwk(self.ec521_key, self.ec521_kid, "P-521"),
        ]
        self.jwks_fetch_count = 0

    def _rsa_jwk(
        self,
        priv: rsa.RSAPrivateKey,
        kid: str,
        *,
        alg: str | None = None,
        use: str = "sig",
    ) -> dict[str, Any]:
        jwk = json.loads(RSAAlgorithm.to_jwk(priv.public_key()))
        jwk["kid"] = kid
        jwk["use"] = use
        if alg is not None:
            jwk["alg"] = alg
        return jwk  # type: ignore[no-any-return]

    def _ec_jwk(
        self,
        priv: ec.EllipticCurvePrivateKey,
        kid: str,
        crv: str,
        *,
        alg: str | None = None,
        use: str = "sig",
    ) -> dict[str, Any]:
        jwk = json.loads(ECAlgorithm.to_jwk(priv.public_key()))
        jwk["kid"] = kid
        jwk["crv"] = crv
        jwk["use"] = use
        if alg is not None:
            jwk["alg"] = alg
        return jwk  # type: ignore[no-any-return]

    def rotate_rsa_key(self) -> str:
        self._active_jwks.append(self._rsa_jwk(self.rsa_rotated_key, self.rsa_rotated_kid))
        return self.rsa_rotated_kid

    def jwks_payload(self) -> dict[str, list[dict[str, Any]]]:
        return {"keys": list(self._active_jwks)}

    def build_jwks_client(
        self,
        *,
        cache_ttl_seconds: int = 300,
        cooldown_seconds: float = 0.0,
        fail_status: int | None = None,
    ) -> JwksClient:
        def handler(request: httpx.Request) -> httpx.Response:
            self.jwks_fetch_count += 1
            if fail_status is not None:
                return httpx.Response(fail_status, json={"error": "down"})
            return httpx.Response(200, json=self.jwks_payload())

        return JwksClient(
            jwks_uri=self.jwks_uri,
            cache_ttl_seconds=cache_ttl_seconds,
            cooldown_seconds=cooldown_seconds,
            transport=httpx.MockTransport(handler),
        )

    def sign(
        self,
        *,
        sub: str = "sub-synthetic-test",
        scope: str = ALL_DESKTOP_SCOPES,
        alg: str = "RS256",
        kid: str | None = None,
        key: Any = None,
        iss: str | None = None,
        aud: str | list[str] | None = None,
        exp: float | None = None,
        nbf: float | None = None,
        iat: float | None = None,
        jti: str | None = None,
        client_id: str | None = None,
        email: str | None = "seller@example.test",
        email_verified: bool = True,
        phone_number: str | None = None,
        phone_number_verified: bool = False,
        extra_claims: dict[str, Any] | None = None,
        extra_headers: dict[str, Any] | None = None,
    ) -> str:
        now = int(time.time())
        if key is None:
            if alg.startswith("RS"):
                key = self.rsa_key
                kid = kid or self.rsa_kid
            elif alg == "ES256":
                key = self.ec256_key
                kid = kid or self.ec256_kid
            elif alg == "ES384":
                key = self.ec384_key
                kid = kid or self.ec384_kid
            elif alg == "ES512":
                key = self.ec521_key
                kid = kid or self.ec521_kid

        claims: dict[str, Any] = {
            "iss": self.issuer if iss is None else iss,
            "sub": sub,
            "aud": self.audience if aud is None else aud,
            "iat": now if iat is None else iat,
            "exp": (now + 3600) if exp is None else exp,
            "jti": jti or f"jti-{uuid.uuid4()}",
            "scope": scope,
            "email_verified": email_verified,
            "phone_number_verified": phone_number_verified,
        }
        if email is not None:
            claims["email"] = email
        if phone_number is not None:
            claims["phone_number"] = phone_number
        if nbf is not None:
            claims["nbf"] = nbf
        if client_id is not None:
            claims["client_id"] = client_id
        if extra_claims:
            claims.update(extra_claims)

        headers: dict[str, Any] = {}
        if kid is not None:
            headers["kid"] = kid
        if extra_headers:
            headers.update(extra_headers)

        return jwt.encode(claims, key, algorithm=alg, headers=headers)

    def sign_der_es256(self, *, sub: str = "sub-der-test") -> str:
        """Build an ES256 JWT whose signature uses ASN.1 DER instead of raw r||s."""
        now = int(time.time())
        header = {"alg": "ES256", "typ": "JWT", "kid": self.ec256_kid}
        payload = {
            "iss": self.issuer,
            "sub": sub,
            "aud": self.audience,
            "iat": now,
            "exp": now + 3600,
            "scope": ALL_DESKTOP_SCOPES,
        }
        signing_input = (
            f"{_b64url(json.dumps(header, separators=(',', ':')).encode())}."
            f"{_b64url(json.dumps(payload, separators=(',', ':')).encode())}"
        )
        der_sig = self.ec256_key.sign(
            signing_input.encode("ascii"),
            ec.ECDSA(hashes.SHA256()),
        )
        # Confirm signature is genuinely DER-encoded (0x30 SEQUENCE header, length != 64).
        assert der_sig[0] == 0x30 and len(der_sig) != 64
        return f"{signing_input}.{_b64url(der_sig)}"

    def sign_unsigned_none(self, *, sub: str = "sub-none") -> str:
        now = int(time.time())
        header = {"alg": "none", "typ": "JWT", "kid": self.rsa_kid}
        payload = {
            "iss": self.issuer,
            "sub": sub,
            "aud": self.audience,
            "iat": now,
            "exp": now + 3600,
            "scope": ALL_DESKTOP_SCOPES,
        }
        return (
            f"{_b64url(json.dumps(header, separators=(',', ':')).encode())}."
            f"{_b64url(json.dumps(payload, separators=(',', ':')).encode())}."
            f"{_b64url(b'sig')}"
        )

    def sign_hs256(self, *, secret: str = "symmetric-confusion-secret-0123456789abcdef") -> str:
        now = int(time.time())
        return jwt.encode(
            {
                "iss": self.issuer,
                "sub": "sub-hs256",
                "aud": self.audience,
                "iat": now,
                "exp": now + 3600,
                "scope": ALL_DESKTOP_SCOPES,
            },
            secret,
            algorithm="HS256",
            headers={"kid": self.rsa_kid},
        )

    def sign_eddsa(self) -> str:
        now = int(time.time())
        return jwt.encode(
            {
                "iss": self.issuer,
                "sub": "sub-eddsa",
                "aud": self.audience,
                "iat": now,
                "exp": now + 3600,
                "scope": ALL_DESKTOP_SCOPES,
            },
            self.ed25519_key,
            algorithm="EdDSA",
            headers={"kid": self.rsa_kid},
        )


class LocalTestWebOidcProvider:
    """In-process OIDC Authorization Code + PKCE S256 fake provider (zero network)."""

    def __init__(
        self,
        *,
        issuer: str = "https://web-auth.example.test/oidc",
        audience: str = "sv-agent-web-aud",
        client_id: str = "sv-agent-web-client",
        client_secret: str = "synthetic-web-client-secret-32bytes!",
        redirect_uri: str = "https://video.sagegogo.com/api/v1/auth/callback",
    ) -> None:
        self.issuer = issuer
        self.audience = audience
        self.client_id = client_id
        self.client_secret = client_secret
        self.redirect_uri = redirect_uri
        self.auth_endpoint = f"{issuer}/auth"
        self.token_endpoint = f"{issuer}/token"
        self.jwks_uri = f"{issuer}/.well-known/jwks.json"
        self.end_session_endpoint = f"{issuer}/logout"
        self.oidc = LocalTestOidcIssuer(
            issuer=issuer,
            audience=audience,
            jwks_uri=self.jwks_uri,
        )
        self._codes: dict[str, dict[str, Any]] = {}
        self.used_codes: set[str] = set()
        self.next_id_token_override: dict[str, Any] = {}
        self.token_endpoint_status_override: int | None = None

    def authorize(
        self,
        *,
        sub: str,
        nonce: str,
        code_challenge: str,
        email: str | None = "seller@example.test",
        email_verified: bool = True,
        name: str = "Lin Xiao",
        extra_claims: dict[str, Any] | None = None,
    ) -> str:
        code = f"code-{uuid.uuid4().hex}"
        self._codes[code] = {
            "sub": sub,
            "nonce": nonce,
            "code_challenge": code_challenge,
            "email": email,
            "email_verified": email_verified,
            "name": name,
            "extra_claims": dict(extra_claims or {}),
        }
        return code

    def build_jwks_client(self) -> JwksClient:
        return self.oidc.build_jwks_client()

    def build_token_client(self, *, public_client: bool = False) -> Any:
        import hashlib
        from urllib.parse import parse_qs

        from app.adapters.identity.oidc_token_client import WebOidcTokenClient

        def handler(request: httpx.Request) -> httpx.Response:
            if self.token_endpoint_status_override is not None:
                return httpx.Response(
                    self.token_endpoint_status_override,
                    json={"error": "upstream_error"},
                )
            if not public_client:
                auth = request.headers.get("authorization", "")
                expected_basic = base64.b64encode(
                    f"{self.client_id}:{self.client_secret}".encode()
                ).decode("ascii")
                if auth != f"Basic {expected_basic}":
                    return httpx.Response(401, json={"error": "invalid_client"})
            form = parse_qs(request.content.decode("utf-8"))
            code = (form.get("code") or [""])[0]
            verifier = (form.get("code_verifier") or [""])[0]
            if not code or code not in self._codes or code in self.used_codes:
                return httpx.Response(400, json={"error": "invalid_grant"})
            entry = self._codes[code]
            computed_challenge = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())
            if computed_challenge != entry["code_challenge"]:
                return httpx.Response(400, json={"error": "invalid_grant"})
            self.used_codes.add(code)

            now = int(time.time())
            extra = dict(entry["extra_claims"])
            extra["nonce"] = entry["nonce"]
            extra["name"] = entry["name"]
            extra.update(self.next_id_token_override.get("extra_claims", {}))
            sign_kwargs: dict[str, Any] = {
                "sub": entry["sub"],
                "email": entry["email"],
                "email_verified": entry["email_verified"],
                "iat": now,
                "exp": now + 600,
                "extra_claims": extra,
            }
            for k, v in self.next_id_token_override.items():
                if k != "extra_claims":
                    sign_kwargs[k] = v
            id_token = self.oidc.sign(**sign_kwargs)
            return httpx.Response(
                200,
                json={
                    "token_type": "Bearer",
                    "access_token": "should-never-be-stored-or-logged",
                    "refresh_token": "should-never-be-stored-or-logged-refresh",
                    "id_token": id_token,
                    "expires_in": 600,
                },
            )

        return WebOidcTokenClient(
            token_endpoint=self.token_endpoint,
            client_id=self.client_id,
            client_secret=None if public_client else self.client_secret,
            public_client=public_client,
            transport=httpx.MockTransport(handler),
        )

