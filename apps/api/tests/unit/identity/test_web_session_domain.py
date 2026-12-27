from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from uuid import uuid4

import pytest
from pydantic import SecretStr

from app.domain.identity.errors import IdentityAuthError
from app.domain.identity.web_session import (
    OidcTxPayload,
    derive_csrf_token,
    generate_csrf_salt,
    generate_pkce_pair,
    hash_web_session_id,
    mask_email,
    open_oidc_tx_cookie,
    parse_and_verify_d13_ticket,
    sanitize_display_name,
    seal_oidc_tx_cookie,
    validate_csrf_origin,
    validate_return_to,
    verify_csrf_token,
)
from app.settings import settings

_SECRET = b"unit-test-web-session-secret-0123456789abcdef"
_PREV_SECRET = b"unit-test-web-session-previous-0123456789abcdef"
_TICKET_SECRET = b"unit-test-d13-ticket-secret-0123456789abcdef"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _sign_d13(claims: dict[str, object], secret: bytes = _TICKET_SECRET) -> str:
    body = _b64(json.dumps(claims, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    sig = _b64(hmac.new(secret, body.encode("ascii"), hashlib.sha256).digest())
    return f"{body}.{sig}"


@pytest.mark.parametrize("raw", [None, "", "/", "/projects", "/projects/123?tab=shots#top"])
def test_validate_return_to_accepts_safe_relative_paths(raw: str | None) -> None:
    expected = "/" if not raw else raw
    assert validate_return_to(raw) == expected


@pytest.mark.parametrize(
    "bad",
    [
        "https://evil.example/phish",
        "http://evil.example",
        "//evil.example/phish",
        "/\\evil.example",
        "/%2f/evil.example",
        "/%5cevil.example",
        "/%252f/evil.example",
        "/projects/../admin",
        "/projects/%2e%2e/admin",
        "javascript:alert(1)",
        "/ok\r\nSet-Cookie: a=b",
        " /leading-space",
        "/api/v1/auth/login",
        "/api/v1/auth/callback?code=1",
        "/api/v1/auth/logout",
        "/api/v1/auth/exchange",
        "/" + ("a" * 600),
    ],
)
def test_validate_return_to_blocks_open_redirect_vectors(bad: str) -> None:
    with pytest.raises(IdentityAuthError) as exc_info:
        validate_return_to(bad)
    assert exc_info.value.status == 400
    assert exc_info.value.code == "INVALID_RETURN_TO"


def test_pkce_and_oidc_tx_cookie_roundtrip_and_expiry() -> None:
    verifier, challenge = generate_pkce_pair()
    expected = _b64(hashlib.sha256(verifier.encode("ascii")).digest())
    assert challenge == expected

    now = int(time.time())
    payload = OidcTxPayload(
        state="s1",
        nonce="n1",
        code_verifier=verifier,
        return_to="/projects",
        exp=now + 120,
    )
    sealed = seal_oidc_tx_cookie(_SECRET, payload)
    opened = open_oidc_tx_cookie([_SECRET], sealed, now=now)
    assert opened == payload
    # Rotation via previous secret still works.
    assert open_oidc_tx_cookie([_PREV_SECRET, _SECRET], sealed, now=now) == payload
    # Wrong key fails closed.
    assert open_oidc_tx_cookie([_PREV_SECRET], sealed, now=now) is None
    # Expired fails closed.
    assert open_oidc_tx_cookie([_SECRET], sealed, now=now + 200) is None


def test_csrf_derivation_and_rotation_safe_verification() -> None:
    sid = uuid4()
    salt = generate_csrf_salt()
    tok = derive_csrf_token(_SECRET, session_id=sid, csrf_salt=salt)
    assert verify_csrf_token([_SECRET], session_id=sid, csrf_salt=salt, provided=tok)
    assert verify_csrf_token(
        [_PREV_SECRET, _SECRET], session_id=sid, csrf_salt=salt, provided=tok
    )
    assert not verify_csrf_token([_SECRET], session_id=sid, csrf_salt=salt, provided="wrong")
    assert not verify_csrf_token([_SECRET], session_id=uuid4(), csrf_salt=salt, provided=tok)
    assert hash_web_session_id(_SECRET, "raw-sid-1") != hash_web_session_id(_SECRET, "raw-sid-2")
    assert len(hash_web_session_id(_SECRET, "raw-sid-1")) == 64


def test_mask_email_and_sanitize_display_name() -> None:
    assert mask_email("Lin@Example.com") == "l***@example.com"
    assert mask_email("a@b.test") == "a***@b.test"
    assert mask_email("invalid") is None
    assert sanitize_display_name("lin@example.com") == "l***"
    assert sanitize_display_name("  Lin\nXiao  ") == "Lin Xiao"
    assert sanitize_display_name("") == "Sage Member"


def test_validate_csrf_origin_rules() -> None:
    allowed = frozenset({"https://video.sagegogo.com"})
    validate_csrf_origin(
        origin="https://video.sagegogo.com",
        sec_fetch_site=None,
        allowed_origins=allowed,
        request_origin="https://video.sagegogo.com",
        require_explicit_origins=True,
    )
    validate_csrf_origin(
        origin=None,
        sec_fetch_site="same-origin",
        allowed_origins=allowed,
        request_origin="https://video.sagegogo.com",
        require_explicit_origins=True,
    )
    with pytest.raises(IdentityAuthError) as e1:
        validate_csrf_origin(
            origin="https://evil.example",
            sec_fetch_site="cross-site",
            allowed_origins=allowed,
            request_origin="https://video.sagegogo.com",
            require_explicit_origins=True,
        )
    assert e1.value.code == "CSRF_ORIGIN_INVALID"

    with pytest.raises(IdentityAuthError) as e2:
        validate_csrf_origin(
            origin=None,
            sec_fetch_site="cross-site",
            allowed_origins=allowed,
            request_origin="https://video.sagegogo.com",
            require_explicit_origins=True,
        )
    assert e2.value.code == "CSRF_ORIGIN_INVALID"

    with pytest.raises(IdentityAuthError) as e3:
        validate_csrf_origin(
            origin=None,
            sec_fetch_site=None,
            allowed_origins=allowed,
            request_origin="https://video.sagegogo.com",
            require_explicit_origins=True,
        )
    assert e3.value.code == "CSRF_ORIGIN_MISSING"

    # Production requires explicit origins (no fallback to request_origin).
    with pytest.raises(IdentityAuthError) as e4:
        validate_csrf_origin(
            origin="https://video.sagegogo.com",
            sec_fetch_site="same-origin",
            allowed_origins=frozenset(),
            request_origin="https://video.sagegogo.com",
            require_explicit_origins=True,
        )
    assert e4.value.code == "CSRF_ORIGIN_INVALID"


def test_d13_ticket_verification_accepts_valid_and_rejects_bad_vectors() -> None:
    now = int(time.time())
    acct = uuid4()
    base = {
        "iss": "sage",
        "aud": "video-workbench",
        "sub": "pub_user_001",
        "acct": acct.hex,
        "role": "owner",
        "jti": "jti_0123456789abcdef",
        "iat": now,
        "exp": now + 60,
        "acct_name": "Northwind Home",
    }
    parsed = parse_and_verify_d13_ticket(
        _sign_d13(base),
        secrets_list=[_TICKET_SECRET],
        expected_issuer="sage",
        expected_audience="video-workbench",
        now=now,
    )
    assert parsed.acct_uuid == acct
    assert parsed.role == "owner"

    # Forbid VOC audience reuse.
    with pytest.raises(IdentityAuthError) as e_voc:
        parse_and_verify_d13_ticket(
            _sign_d13({**base, "aud": "customer-voice-workbench"}),
            secrets_list=[_TICKET_SECRET],
            expected_issuer="sage",
            expected_audience="customer-voice-workbench",
            now=now,
        )
    assert e_voc.value.status == 503
    assert e_voc.value.code == "TICKET_AUTH_DISABLED"

    # Expired, wrong sig, wrong aud, wrong iss, TTL > 120, guest role, email sub.
    cases = [
        ({**base, "iat": now - 100, "exp": now - 10}, _TICKET_SECRET, 401, "TICKET_EXPIRED"),
        (base, b"wrong-secret-0123456789abcdef012345", 401, "TICKET_INVALID"),
        ({**base, "aud": "other-aud"}, _TICKET_SECRET, 401, "TICKET_INVALID"),
        ({**base, "iss": "evil"}, _TICKET_SECRET, 401, "TICKET_INVALID"),
        ({**base, "exp": now + 180}, _TICKET_SECRET, 401, "TICKET_INVALID"),
        ({**base, "role": "guest"}, _TICKET_SECRET, 403, "TICKET_ROLE_FORBIDDEN"),
        ({**base, "sub": "user@example.com"}, _TICKET_SECRET, 401, "TICKET_INVALID"),
    ]
    for claims, sec, status, code in cases:
        with pytest.raises(IdentityAuthError) as exc_info:
            parse_and_verify_d13_ticket(
                _sign_d13(claims, secret=sec),
                secrets_list=[_TICKET_SECRET],
                expected_issuer="sage",
                expected_audience="video-workbench",
                now=now,
            )
        assert exc_info.value.status == status
        assert exc_info.value.code == code


def test_production_startup_requires_explicit_https_web_allowed_origins(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.api.auth import validate_startup_security

    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(
        settings,
        "database_url",
        "postgresql+asyncpg://app:strong-prod-secret@db:5432/rem",
    )
    monkeypatch.setattr(
        settings,
        "credential_encryption_key",
        SecretStr("MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="),
    )
    monkeypatch.setattr(settings, "identity_hash_key", SecretStr("strong-hash-key"))
    monkeypatch.setattr(settings, "resource_ticket_secret", SecretStr("strong-ticket-secret"))
    monkeypatch.setattr(settings, "metrics_scrape_token", SecretStr("strong-metrics-token"))
    monkeypatch.setattr(settings, "redis_url", "redis://:strong-redis-secret@redis:6379/0")
    monkeypatch.setattr(settings, "break_glass_access_enabled", False)
    monkeypatch.setattr(settings, "sage_desktop_oidc_issuer", "https://auth.example.com/oidc")
    monkeypatch.setattr(
        settings, "sage_desktop_oidc_jwks_uri", "https://auth.example.com/.well-known/jwks.json"
    )
    monkeypatch.setattr(settings, "sage_desktop_oidc_audience", "sv-desktop")
    monkeypatch.setattr(settings, "web_ticket_auth_enabled", True)
    monkeypatch.setattr(settings, "web_ticket_secret", SecretStr("t" * 32))
    monkeypatch.setattr(settings, "web_ticket_audience", "video-workbench")
    monkeypatch.setattr(settings, "web_session_secret", SecretStr("s" * 32))

    # Empty REM_WEB_ALLOWED_ORIGINS must fail closed in production.
    monkeypatch.setattr(settings, "web_allowed_origins", "")
    with pytest.raises(RuntimeError, match="REM_WEB_ALLOWED_ORIGINS"):
        validate_startup_security(settings)

    # HTTP origin must fail closed in production.
    monkeypatch.setattr(settings, "web_allowed_origins", "http://video.sagegogo.com")
    with pytest.raises(RuntimeError, match="https://"):
        validate_startup_security(settings)

    # Valid explicit HTTPS origin passes.
    monkeypatch.setattr(settings, "web_allowed_origins", "https://video.sagegogo.com")
    validate_startup_security(settings)

    # VOC audience forbidden.
    monkeypatch.setattr(settings, "web_ticket_audience", "customer-voice-workbench")
    with pytest.raises(RuntimeError, match="REM_WEB_TICKET_AUDIENCE"):
        validate_startup_security(settings)
