"""Helper to mint local D13 one-time launch tickets for load tests only."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import uuid


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def mint_d13_ticket(
    *,
    secret: str,
    issuer: str,
    audience: str,
    subject: str,
    acct_uuid: str,
    role: str = "owner",
    ttl_seconds: int = 60,
    now: int | None = None,
    jti: str | None = None,
) -> str:
    """Create a valid HMAC-SHA256 D13 launch ticket matching web_session.parse_and_verify_d13_ticket."""
    ts = int(time.time()) if now is None else int(now)
    payload = {
        "iss": issuer,
        "aud": audience,
        "sub": subject,
        "acct": acct_uuid,
        "role": role,
        "jti": jti or f"v2-load-{uuid.uuid4().hex}",
        "iat": ts,
        "exp": ts + max(5, min(ttl_seconds, 120)),
    }
    body_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    body_b64 = _b64url_encode(body_bytes)
    sig = hmac.new(secret.encode("utf-8"), body_b64.encode("ascii"), hashlib.sha256).digest()
    return f"{body_b64}.{_b64url_encode(sig)}"
