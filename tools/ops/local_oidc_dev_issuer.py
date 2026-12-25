"""Local development & E2E OIDC JWKS issuer (NEVER use in production).

Generates a fresh ephemeral RSA-2048 keypair in memory on startup (zero static
private keys committed to the repository) and serves:
- GET  /health                  -> {"status": "ok"}
- GET  /.well-known/jwks.json   -> JWKS containing the current public key
- POST /dev/token               -> signs an RS256 Desktop Bearer JWT for dev/E2E
"""

from __future__ import annotations

import json
import os
import time
import uuid
from typing import Any

import jwt
import uvicorn
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from jwt.algorithms import RSAAlgorithm

DEFAULT_ISSUER = "http://dev-oidc:8090"
DEFAULT_AUDIENCE = "sv-agent-local"
DEFAULT_SCOPES = "desktop.commerce.read desktop.store desktop.governance.write"
DEFAULT_SUB = "dev-e2e-sub"
DEFAULT_EMAIL = "dev-e2e@example.test"


def create_dev_oidc_app(
    *,
    issuer: str | None = None,
    audience: str | None = None,
) -> FastAPI:
    eff_issuer = (issuer or os.environ.get("DEV_OIDC_ISSUER") or DEFAULT_ISSUER).strip()
    eff_audience = (audience or os.environ.get("DEV_OIDC_AUDIENCE") or DEFAULT_AUDIENCE).strip()
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    kid = f"dev-rsa-{uuid.uuid4().hex[:12]}"
    jwk_dict = json.loads(RSAAlgorithm.to_jwk(private_key.public_key()))
    jwk_dict["kid"] = kid
    jwk_dict["use"] = "sig"
    jwk_dict["alg"] = "RS256"

    app = FastAPI(title="Local Dev OIDC Issuer", docs_url=None, redoc_url=None)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["*"],
    )

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/.well-known/jwks.json")
    async def jwks() -> dict[str, list[dict[str, Any]]]:
        return {"keys": [jwk_dict]}

    @app.post("/dev/token")
    async def issue_dev_token(request: Request) -> dict[str, Any]:
        body: dict[str, Any] = {}
        raw = await request.body()
        if raw.strip():
            parsed = json.loads(raw.decode("utf-8"))
            if isinstance(parsed, dict):
                body = parsed
        now = int(time.time())
        ttl = int(body.get("ttl_seconds", 3600))
        sub = str(body.get("sub", DEFAULT_SUB))
        scope = body.get("scope", DEFAULT_SCOPES)
        if isinstance(scope, list):
            scope = " ".join(str(item) for item in scope)
        claims: dict[str, Any] = {
            "iss": str(body.get("iss", eff_issuer)),
            "sub": sub,
            "aud": body.get("aud", eff_audience),
            "iat": now,
            "nbf": now - 5,
            "exp": now + ttl,
            "jti": str(body.get("jti", f"dev-jti-{uuid.uuid4()}")),
            "scope": str(scope),
            "email": body.get("email", DEFAULT_EMAIL),
            "email_verified": bool(body.get("email_verified", True)),
            "phone_number_verified": bool(body.get("phone_number_verified", False)),
        }
        if body.get("billing_account_id"):
            claims["billing_account_id"] = str(body["billing_account_id"])
        token = jwt.encode(
            claims,
            private_key,
            algorithm="RS256",
            headers={"kid": kid},
        )
        return {
            "access_token": token,
            "token_type": "Bearer",
            "expires_in": ttl,
            "issuer": claims["iss"],
            "audience": claims["aud"],
            "sub": sub,
        }

    return app


app = create_dev_oidc_app()


def main() -> int:
    host = os.environ.get("DEV_OIDC_HOST", "0.0.0.0")
    port = int(os.environ.get("DEV_OIDC_PORT", "8090"))
    uvicorn.run(app, host=host, port=port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
