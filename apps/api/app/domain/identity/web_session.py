"""Pure domain primitives for Web Studio BFF sessions, OIDC PKCE, CSRF & D13 tickets.

Security invariants (B1 / ADR 0018):
- Cookies use `__Host-` prefix with `HttpOnly; Secure; SameSite=Lax; Path=/` (no `Domain`).
- Database stores only HMAC-SHA256 hashes of session IDs and launch ticket JTIs, plus a
  per-session salt used to derive the synchronizer CSRF token (no raw secrets/tokens stored).
- ID tokens are verified via PyJWT using the same strict preflight & JWK checks as Desktop
  Bearer v1.2, plus mandatory `nonce` verification and multi-audience `azp` verification.
- D13 launch ticket verification uses constant-time HMAC-SHA256, forbids reusing VOC's
  `customer-voice-workbench` audience, rejects `guest`, and caps TTL at <= 120 seconds.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import re
import secrets
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote, urlsplit, urlunsplit
from uuid import UUID

import jwt
from cryptography.fernet import Fernet, InvalidToken

from app.domain.identity.errors import IdentityAuthError
from app.domain.identity.jwt_verifier import (
    CLOCK_SKEW_SECONDS,
    build_public_key_from_jwk,
    preflight_parse_jwt,
)
from app.domain.identity.models import normalize_e164_phone
from app.domain.tenancy.models import TenantRole
from app.settings import Settings

WEB_SESSION_COOKIE_NAME = "__Host-sv_session"
WEB_OIDC_TX_COOKIE_NAME = "__Host-sv_oidc_tx"
CSRF_HEADER_NAME = "X-CSRF-Token"
OIDC_TX_TTL_SECONDS = 300
MIN_WEB_SECRET_BYTES = 32
MAX_RETURN_TO_BYTES = 512

FORBIDDEN_TICKET_AUDIENCES: frozenset[str] = frozenset({"customer-voice-workbench"})
ALLOWED_TICKET_ROLES: frozenset[TenantRole] = frozenset(
    {"owner", "admin", "member", "billing_admin"}
)
_AUTH_LOOP_PREFIXES: tuple[str, ...] = (
    "/api/v1/auth/login",
    "/api/v1/auth/callback",
    "/api/v1/auth/logout",
    "/api/v1/auth/exchange",
)
_TICKET_SUB_RE = re.compile(r"^[A-Za-z0-9_-]{6,64}$")
_TICKET_JTI_RE = re.compile(r"^[A-Za-z0-9_.:-]{8,128}$")
_B64URL_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_EPHEMERAL_DEV_WEB_SESSION_SECRET: bytes = secrets.token_bytes(32)


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode_strict(segment: str) -> bytes | None:
    if not segment or "=" in segment or not _B64URL_RE.fullmatch(segment):
        return None
    padded = segment + ("=" * ((4 - (len(segment) % 4)) % 4))
    try:
        return base64.urlsafe_b64decode(padded.encode("ascii"))
    except (binascii.Error, ValueError):
        return None


def resolve_web_session_secrets(cfg: Settings) -> tuple[bytes, ...]:
    """Return primary (+ optional previous) web session secret bytes."""
    slots: list[bytes] = []
    for secret in (cfg.web_session_secret, cfg.web_session_secret_previous):
        if secret is None:
            continue
        raw = secret.get_secret_value()
        if raw.strip():
            slots.append(raw.encode("utf-8"))
    if slots:
        return tuple(slots)
    if cfg.environment == "production":
        return ()
    return (_EPHEMERAL_DEV_WEB_SESSION_SECRET,)


def resolve_web_ticket_secrets(cfg: Settings) -> tuple[bytes, ...]:
    """Return primary (+ optional previous) D13 launch ticket secret bytes."""
    slots: list[bytes] = []
    for secret in (cfg.web_ticket_secret, cfg.web_ticket_secret_previous):
        if secret is None:
            continue
        raw = secret.get_secret_value()
        if raw.strip():
            slots.append(raw.encode("utf-8"))
    return tuple(slots)


def generate_raw_session_id() -> str:
    return secrets.token_urlsafe(32)


def generate_csrf_salt() -> str:
    return secrets.token_hex(16)


def hash_web_session_id(secret: bytes, raw_sid: str) -> str:
    msg = f"web_session:v1:{raw_sid}".encode()
    return hmac.new(secret, msg, hashlib.sha256).hexdigest()


def hash_web_session_id_candidates(secrets_list: Sequence[bytes], raw_sid: str) -> tuple[str, ...]:
    return tuple(hash_web_session_id(secret, raw_sid) for secret in secrets_list)


def hash_launch_ticket_jti(secret: bytes, *, issuer: str, audience: str, jti: str) -> str:
    msg = f"web_ticket_jti:v1:{issuer}\n{audience}\n{jti}".encode()
    return hmac.new(secret, msg, hashlib.sha256).hexdigest()


def derive_csrf_token(secret: bytes, *, session_id: UUID, csrf_salt: str) -> str:
    msg = f"web_csrf:v1:{session_id}:{csrf_salt}".encode()
    return hmac.new(secret, msg, hashlib.sha256).hexdigest()


def verify_csrf_token(
    secrets_list: Sequence[bytes],
    *,
    session_id: UUID,
    csrf_salt: str,
    provided: str | None,
) -> bool:
    if not secrets_list or not provided or not provided.strip():
        return False
    provided_bytes = provided.strip().encode("utf-8")
    matched = False
    for secret in secrets_list:
        expected = derive_csrf_token(
            secret, session_id=session_id, csrf_salt=csrf_salt
        ).encode("utf-8")
        matched = hmac.compare_digest(provided_bytes, expected) or matched
    return matched


def generate_pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = _b64url_encode(hashlib.sha256(verifier.encode("ascii")).digest())
    return verifier, challenge


def _derive_oidc_tx_fernet(secret: bytes) -> Fernet:
    key_bytes = hmac.new(secret, b"sv-agent:oidc-tx:fernet:v1", hashlib.sha256).digest()
    return Fernet(base64.urlsafe_b64encode(key_bytes))


@dataclass(frozen=True, slots=True)
class OidcTxPayload:
    state: str
    nonce: str
    code_verifier: str
    return_to: str
    exp: int


def seal_oidc_tx_cookie(secret: bytes, payload: OidcTxPayload) -> str:
    raw = json.dumps(
        {
            "state": payload.state,
            "nonce": payload.nonce,
            "code_verifier": payload.code_verifier,
            "return_to": payload.return_to,
            "exp": payload.exp,
        },
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return _derive_oidc_tx_fernet(secret).encrypt(raw).decode("ascii")


def open_oidc_tx_cookie(
    secrets_list: Sequence[bytes],
    cookie_val: str | None,
    *,
    now: int | None = None,
) -> OidcTxPayload | None:
    if not secrets_list or not cookie_val or not cookie_val.strip():
        return None
    token_bytes = cookie_val.strip().encode("ascii", errors="ignore")
    plaintext: bytes | None = None
    for secret in secrets_list:
        try:
            plaintext = _derive_oidc_tx_fernet(secret).decrypt(
                token_bytes, ttl=OIDC_TX_TTL_SECONDS + 30
            )
            break
        except (InvalidToken, ValueError):
            continue
    if plaintext is None:
        return None
    try:
        data = json.loads(plaintext.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    state = data.get("state")
    nonce = data.get("nonce")
    code_verifier = data.get("code_verifier")
    return_to = data.get("return_to")
    exp = data.get("exp")
    if not all(isinstance(v, str) and v for v in (state, nonce, code_verifier, return_to)):
        return None
    if not isinstance(exp, int) or isinstance(exp, bool):
        return None
    current = int(time.time()) if now is None else now
    if exp < current:
        return None
    return OidcTxPayload(
        state=state,  # type: ignore[arg-type]
        nonce=nonce,  # type: ignore[arg-type]
        code_verifier=code_verifier,  # type: ignore[arg-type]
        return_to=return_to,  # type: ignore[arg-type]
        exp=exp,
    )


def validate_return_to(raw: str | None) -> str:
    """Allow strictly same-origin relative paths to block open redirects."""
    if raw is None or raw == "":
        return "/"
    if raw != raw.strip():
        raise IdentityAuthError(
            status=400,
            code="INVALID_RETURN_TO",
            title="Invalid return path",
            detail="Return destination must be a same-origin relative path.",
        )
    if len(raw.encode("utf-8")) > MAX_RETURN_TO_BYTES:
        raise IdentityAuthError(
            status=400,
            code="INVALID_RETURN_TO",
            title="Invalid return path",
            detail="Return destination exceeds maximum allowed length.",
        )
    if not raw.startswith("/") or raw.startswith(("//", "/\\")):
        raise IdentityAuthError(
            status=400,
            code="INVALID_RETURN_TO",
            title="Invalid return path",
            detail="Return destination must be a same-origin relative path.",
        )
    if "\\" in raw or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw):
        raise IdentityAuthError(
            status=400,
            code="INVALID_RETURN_TO",
            title="Invalid return path",
            detail="Return destination contains forbidden characters.",
        )
    parsed = urlsplit(raw)
    if parsed.scheme or parsed.netloc:
        raise IdentityAuthError(
            status=400,
            code="INVALID_RETURN_TO",
            title="Invalid return path",
            detail="Return destination must not include a scheme or host.",
        )
    decoded = raw
    for _ in range(2):
        next_decoded = unquote(decoded)
        if "\\" in next_decoded or any(
            ord(ch) < 0x20 or ord(ch) == 0x7F for ch in next_decoded
        ):
            raise IdentityAuthError(
                status=400,
                code="INVALID_RETURN_TO",
                title="Invalid return path",
                detail="Return destination contains encoded forbidden characters.",
            )
        if next_decoded.startswith(("//", "/\\")):
            raise IdentityAuthError(
                status=400,
                code="INVALID_RETURN_TO",
                title="Invalid return path",
                detail="Return destination must not resolve to another origin.",
            )
        dec_parsed = urlsplit(next_decoded)
        if dec_parsed.scheme or dec_parsed.netloc:
            raise IdentityAuthError(
                status=400,
                code="INVALID_RETURN_TO",
                title="Invalid return path",
                detail="Return destination must not include an encoded scheme or host.",
            )
        if ".." in dec_parsed.path.split("/"):
            raise IdentityAuthError(
                status=400,
                code="INVALID_RETURN_TO",
                title="Invalid return path",
                detail="Return destination must not contain path traversal segments.",
            )
        decoded = next_decoded
    if ".." in parsed.path.split("/"):
        raise IdentityAuthError(
            status=400,
            code="INVALID_RETURN_TO",
            title="Invalid return path",
            detail="Return destination must not contain path traversal segments.",
        )
    if any(
        parsed.path == prefix or parsed.path.startswith(f"{prefix}/")
        for prefix in _AUTH_LOOP_PREFIXES
    ):
        raise IdentityAuthError(
            status=400,
            code="INVALID_RETURN_TO",
            title="Invalid return path",
            detail="Return destination must not point to an authentication endpoint.",
        )
    return raw


def mask_email(email: str | None) -> str | None:
    if not email:
        return None
    cleaned = email.strip().lower()
    if "@" not in cleaned:
        return None
    local, domain = cleaned.split("@", 1)
    if not local or not domain:
        return None
    return f"{local[0]}***@{domain}"


def sanitize_display_name(raw: str | None, *, fallback: str = "Sage Member") -> str:
    if not raw:
        return fallback
    replaced = "".join(" " if (ord(ch) < 0x20 or ord(ch) == 0x7F) else ch for ch in raw)
    cleaned = " ".join(replaced.split())
    if not cleaned:
        return fallback
    if "@" in cleaned:
        local = cleaned.split("@", 1)[0]
        return (f"{local[0]}***" if local else fallback)[:120]
    return cleaned[:120]


def normalize_origin(raw: str) -> str | None:
    cleaned = raw.strip()
    if not cleaned or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in cleaned):
        return None
    parsed = urlsplit(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"} or not parsed.hostname:
        return None
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        return None
    if parsed.path not in {"", "/"}:
        return None
    host = parsed.hostname.lower()
    if ":" in host:
        host = f"[{host}]"
    try:
        port = parsed.port
    except ValueError:
        return None
    default_port = 443 if scheme == "https" else 80
    netloc = host if port is None or port == default_port else f"{host}:{port}"
    return urlunsplit((scheme, netloc, "", "", ""))


def validate_csrf_origin(
    *,
    origin: str | None,
    sec_fetch_site: str | None,
    allowed_origins: frozenset[str],
    request_origin: str,
    require_explicit_origins: bool = False,
) -> None:
    """Validate Origin (or Sec-Fetch-Site when Origin absent) against allowed origins."""
    normalized_allowed = {
        norm for raw in allowed_origins if (norm := normalize_origin(raw)) is not None
    }
    if normalized_allowed:
        effective_allowed = normalized_allowed
    elif require_explicit_origins:
        raise IdentityAuthError(
            status=403,
            code="CSRF_ORIGIN_INVALID",
            title="Cross-site request blocked",
            detail="Allowed web origins are not configured.",
        )
    else:
        norm_req = normalize_origin(request_origin)
        effective_allowed = {norm_req} if norm_req else set()

    if origin is not None and origin.strip():
        norm_origin = normalize_origin(origin)
        if norm_origin is None or norm_origin not in effective_allowed:
            raise IdentityAuthError(
                status=403,
                code="CSRF_ORIGIN_INVALID",
                title="Cross-site request blocked",
                detail="Request origin is not permitted.",
            )
        return

    sfs = (sec_fetch_site or "").strip().lower()
    if sfs == "same-origin":
        return
    if sfs:
        raise IdentityAuthError(
            status=403,
            code="CSRF_ORIGIN_INVALID",
            title="Cross-site request blocked",
            detail="Cross-site requests are not permitted.",
        )
    raise IdentityAuthError(
        status=403,
        code="CSRF_ORIGIN_MISSING",
        title="Origin validation required",
        detail="Missing Origin and Sec-Fetch-Site headers.",
    )


@dataclass(frozen=True, slots=True)
class VerifiedWebIdTokenClaims:
    issuer: str
    subject: str
    audience: tuple[str, ...]
    exp: float
    iat: float | None
    jti: str | None
    email: str | None
    email_verified: bool
    phone_number_e164: str | None
    phone_number_verified: bool
    display_name: str
    billing_account_id: UUID | None
    tenant_id: UUID | None


def decode_and_verify_web_id_token(
    id_token: str,
    jwk: dict[str, Any],
    *,
    expected_issuer: str,
    expected_audience: str,
    expected_client_id: str,
    expected_nonce: str,
    clock_skew_seconds: int = CLOCK_SKEW_SECONDS,
) -> VerifiedWebIdTokenClaims:
    """Strictly verify an OIDC ID token including signature, iss, aud, exp, azp, and nonce."""
    try:
        preflight = preflight_parse_jwt(id_token)
        public_key = build_public_key_from_jwk(jwk, preflight.alg)
    except IdentityAuthError as exc:
        raise IdentityAuthError(
            status=401,
            code="OIDC_TOKEN_INVALID",
            title="ID token invalid",
            detail=exc.detail,
        ) from exc

    try:
        claims = jwt.decode(
            preflight.raw_token,
            key=public_key,
            algorithms=[preflight.alg],
            issuer=expected_issuer,
            audience=expected_audience,
            leeway=clock_skew_seconds,
            options={
                "require": ["exp", "iss", "aud", "sub", "nonce"],
                "verify_signature": True,
                "verify_exp": True,
                "verify_nbf": True,
                "verify_iss": True,
                "verify_aud": True,
            },
        )
    except jwt.PyJWTError as exc:
        raise IdentityAuthError(
            status=401,
            code="OIDC_TOKEN_INVALID",
            title="ID token invalid",
            detail="The identity token failed verification.",
        ) from exc

    iss_claim = claims.get("iss")
    if not isinstance(iss_claim, str) or iss_claim != expected_issuer:
        raise IdentityAuthError(
            status=401,
            code="OIDC_TOKEN_INVALID",
            title="ID token invalid",
            detail="The identity token issuer does not match configuration.",
        )

    nonce_claim = claims.get("nonce")
    if not isinstance(nonce_claim, str) or not hmac.compare_digest(
        nonce_claim.encode("utf-8"), expected_nonce.encode("utf-8")
    ):
        raise IdentityAuthError(
            status=401,
            code="OIDC_NONCE_MISMATCH",
            title="Nonce verification failed",
            detail="The identity token nonce did not match the login transaction.",
        )

    aud_raw = claims.get("aud")
    if isinstance(aud_raw, str):
        audiences = (aud_raw,)
    elif isinstance(aud_raw, list) and all(isinstance(a, str) for a in aud_raw):
        audiences = tuple(aud_raw)
    else:
        raise IdentityAuthError(
            status=401,
            code="OIDC_TOKEN_INVALID",
            title="ID token invalid",
            detail="The identity token audience claim is invalid.",
        )

    # OIDC Core §3.1.3.7: multi-audience ID tokens MUST carry azp == client_id.
    if len(audiences) > 1 and claims.get("azp") != expected_client_id:
        raise IdentityAuthError(
            status=401,
            code="OIDC_TOKEN_INVALID",
            title="ID token invalid",
            detail="Multi-audience identity token azp does not match client_id.",
        )

    def _opt_uuid(val: Any) -> UUID | None:
        if val is None:
            return None
        if not isinstance(val, str) or not val.strip():
            raise IdentityAuthError(
                status=401,
                code="OIDC_TOKEN_INVALID",
                title="ID token invalid",
                detail="Invalid UUID claim in identity token.",
            )
        try:
            return UUID(val.strip())
        except ValueError as exc:
            raise IdentityAuthError(
                status=401,
                code="OIDC_TOKEN_INVALID",
                title="ID token invalid",
                detail="Invalid UUID claim in identity token.",
            ) from exc

    email_raw = claims.get("email")
    email = email_raw.strip().lower() if isinstance(email_raw, str) and email_raw.strip() else None
    email_verified = claims.get("email_verified") is True
    phone_verified = claims.get("phone_number_verified") is True
    phone_raw = claims.get("phone_number")
    phone_e164 = (
        normalize_e164_phone(phone_raw)
        if phone_verified and isinstance(phone_raw, str)
        else None
    )
    raw_display = claims.get("name") or claims.get("nickname") or claims.get("preferred_username")
    display_name = sanitize_display_name(raw_display if isinstance(raw_display, str) else None)
    jti_raw = claims.get("jti")
    jti = jti_raw.strip() if isinstance(jti_raw, str) and jti_raw.strip() else None

    return VerifiedWebIdTokenClaims(
        issuer=iss_claim,
        subject=str(claims["sub"]).strip(),
        audience=audiences,
        exp=float(claims["exp"]),
        iat=float(claims["iat"]) if "iat" in claims else None,
        jti=jti,
        email=email,
        email_verified=email_verified,
        phone_number_e164=phone_e164,
        phone_number_verified=phone_verified,
        display_name=display_name,
        billing_account_id=_opt_uuid(claims.get("billing_account_id")),
        tenant_id=_opt_uuid(claims.get("tenant_id")),
    )


@dataclass(frozen=True, slots=True)
class VerifiedLaunchTicket:
    issuer: str
    audience: str
    subject: str
    acct_uuid: UUID
    role: TenantRole
    jti: str
    iat: int
    exp: int
    acct_name: str | None


def parse_and_verify_d13_ticket(
    raw_ticket: str,
    *,
    secrets_list: Sequence[bytes],
    expected_issuer: str,
    expected_audience: str,
    max_ttl_seconds: int = 120,
    now: int | None = None,
) -> VerifiedLaunchTicket:
    """Verify a D13 HMAC-SHA256 one-time launch ticket (no padding, TTL <= 120s)."""
    if not secrets_list or not expected_audience.strip():
        raise IdentityAuthError(
            status=503,
            code="TICKET_AUTH_DISABLED",
            title="Launch ticket sign-in disabled",
            detail="One-time ticket exchange is not configured.",
        )
    if expected_audience.strip() in FORBIDDEN_TICKET_AUDIENCES:
        raise IdentityAuthError(
            status=503,
            code="TICKET_AUTH_DISABLED",
            title="Launch ticket sign-in disabled",
            detail="Launch ticket audience must not reuse another workbench audience.",
        )
    if not raw_ticket or any(ch.isspace() for ch in raw_ticket):
        raise IdentityAuthError(
            status=401,
            code="TICKET_INVALID",
            title="Launch ticket invalid",
            detail="Launch ticket format is invalid.",
        )
    parts = raw_ticket.split(".")
    if len(parts) != 2:
        raise IdentityAuthError(
            status=401,
            code="TICKET_INVALID",
            title="Launch ticket invalid",
            detail="Launch ticket must contain two base64url segments.",
        )
    body_b64, sig_b64 = parts
    body_bytes = _b64url_decode_strict(body_b64)
    sig_bytes = _b64url_decode_strict(sig_b64)
    if body_bytes is None or sig_bytes is None:
        raise IdentityAuthError(
            status=401,
            code="TICKET_INVALID",
            title="Launch ticket invalid",
            detail="Launch ticket encoding is invalid.",
        )

    body_ascii = body_b64.encode("ascii")
    sig_valid = False
    for secret in secrets_list:
        expected_sig = hmac.new(secret, body_ascii, hashlib.sha256).digest()
        sig_valid = hmac.compare_digest(sig_bytes, expected_sig) or sig_valid
    if not sig_valid:
        raise IdentityAuthError(
            status=401,
            code="TICKET_INVALID",
            title="Launch ticket invalid",
            detail="Launch ticket signature verification failed.",
        )

    try:
        claims = json.loads(body_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise IdentityAuthError(
            status=401,
            code="TICKET_INVALID",
            title="Launch ticket invalid",
            detail="Launch ticket payload is not valid JSON.",
        ) from exc
    if not isinstance(claims, dict):
        raise IdentityAuthError(
            status=401,
            code="TICKET_INVALID",
            title="Launch ticket invalid",
            detail="Launch ticket payload must be a JSON object.",
        )

    required = ("iss", "aud", "sub", "acct", "role", "jti", "iat", "exp")
    if any(k not in claims for k in required):
        raise IdentityAuthError(
            status=401,
            code="TICKET_INVALID",
            title="Launch ticket invalid",
            detail="Launch ticket is missing required claims.",
        )

    iss = claims["iss"]
    aud = claims["aud"]
    sub = claims["sub"]
    acct = claims["acct"]
    role = claims["role"]
    jti = claims["jti"]
    iat = claims["iat"]
    exp = claims["exp"]

    if not isinstance(iss, str) or iss != expected_issuer:
        raise IdentityAuthError(
            status=401,
            code="TICKET_INVALID",
            title="Launch ticket invalid",
            detail="Launch ticket issuer mismatch.",
        )
    if not isinstance(aud, str) or aud != expected_audience.strip():
        raise IdentityAuthError(
            status=401,
            code="TICKET_INVALID",
            title="Launch ticket invalid",
            detail="Launch ticket audience mismatch.",
        )
    if not isinstance(sub, str) or not _TICKET_SUB_RE.fullmatch(sub):
        raise IdentityAuthError(
            status=401,
            code="TICKET_INVALID",
            title="Launch ticket invalid",
            detail="Launch ticket subject is invalid.",
        )
    if not isinstance(jti, str) or not _TICKET_JTI_RE.fullmatch(jti):
        raise IdentityAuthError(
            status=401,
            code="TICKET_INVALID",
            title="Launch ticket invalid",
            detail="Launch ticket identifier is invalid.",
        )
    if not isinstance(acct, str):
        raise IdentityAuthError(
            status=401,
            code="TICKET_INVALID",
            title="Launch ticket invalid",
            detail="Launch ticket account identifier is invalid.",
        )
    try:
        acct_uuid = UUID(acct.strip())
    except ValueError as exc:
        raise IdentityAuthError(
            status=401,
            code="TICKET_INVALID",
            title="Launch ticket invalid",
            detail="Launch ticket account identifier must be a UUID or 32-char hex ID.",
        ) from exc

    if (
        not isinstance(iat, (int, float))
        or isinstance(iat, bool)
        or not isinstance(exp, (int, float))
        or isinstance(exp, bool)
    ):
        raise IdentityAuthError(
            status=401,
            code="TICKET_INVALID",
            title="Launch ticket invalid",
            detail="Launch ticket timestamps must be numeric.",
        )
    effective_max_ttl = min(max(1, max_ttl_seconds), 120)
    if exp <= iat or (exp - iat) > effective_max_ttl:
        raise IdentityAuthError(
            status=401,
            code="TICKET_INVALID",
            title="Launch ticket invalid",
            detail="Launch ticket lifetime exceeds allowed maximum.",
        )
    current = int(time.time()) if now is None else now
    if iat > current + 30:
        raise IdentityAuthError(
            status=401,
            code="TICKET_INVALID",
            title="Launch ticket invalid",
            detail="Launch ticket issued-at timestamp is in the future.",
        )
    if current > exp + 5:
        raise IdentityAuthError(
            status=401,
            code="TICKET_EXPIRED",
            title="Launch ticket expired",
            detail="Launch ticket has expired.",
        )

    if not isinstance(role, str) or role not in ALLOWED_TICKET_ROLES:
        raise IdentityAuthError(
            status=403,
            code="TICKET_ROLE_FORBIDDEN",
            title="Role not permitted",
            detail="This role cannot access the product video workbench.",
        )

    raw_acct_name = claims.get("acct_name")
    acct_name = (
        sanitize_display_name(raw_acct_name, fallback="Workspace")
        if isinstance(raw_acct_name, str) and raw_acct_name.strip()
        else None
    )

    return VerifiedLaunchTicket(
        issuer=iss,
        audience=aud,
        subject=sub,
        acct_uuid=acct_uuid,
        role=role,  # type: ignore[arg-type]
        jti=jti,
        iat=int(iat),
        exp=int(exp),
        acct_name=acct_name,
    )
