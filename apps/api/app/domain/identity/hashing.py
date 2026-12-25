"""Privacy-safe hashing helpers for identity lookup, tombstones, and audit events.

Per Sage-Native-soul `docs/contracts/desktop-identity-provisioning-v1.md:L82`,
audit event `sub_hash` is explicitly defined as SHA-256 of the raw subject.
All other hashes (`email_hash`, `phone_e164_hash`, `subject_hash`, `ip_hash`,
`device_hash`, `ua_hash`) are not mandated to be bare SHA-256, so we use
domain-separated keyed HMAC-SHA256 backed by `REM_IDENTITY_HASH_KEY`.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets

from app.settings import Settings

_EPHEMERAL_DEV_HASH_KEY: bytes = secrets.token_bytes(32)


def sha256_subject_audit_hash(subject: str) -> str:
    """Audit event `sub_hash` per desktop-identity-provisioning-v1.md:L82."""
    return hashlib.sha256(subject.encode("utf-8")).hexdigest()


def keyed_identity_hash(key: bytes, *, domain: str, value: str) -> str:
    """Domain-separated HMAC-SHA256 for PII lookup and anti-abuse identifiers."""
    message = f"{domain}:{value}".encode()
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def resolve_identity_hash_key(cfg: Settings) -> bytes:
    """Return the configured HMAC key, failing closed in production."""
    if cfg.identity_hash_key is not None:
        raw = cfg.identity_hash_key.get_secret_value()
        if raw.strip():
            return raw.encode("utf-8")
    if cfg.environment == "production":
        raise RuntimeError(
            "Production startup blocked: REM_IDENTITY_HASH_KEY is required."
        )
    return _EPHEMERAL_DEV_HASH_KEY


def hash_email(key: bytes, email: str) -> str:
    return keyed_identity_hash(key, domain="email", value=email.strip().lower())


def hash_phone_e164(key: bytes, phone_e164: str) -> str:
    return keyed_identity_hash(key, domain="phone_e164", value=phone_e164.strip())


def hash_subject_lookup(key: bytes, issuer: str, subject: str) -> str:
    return keyed_identity_hash(key, domain="subject", value=f"{issuer}\n{subject}")


def hash_ip(key: bytes, ip: str) -> str:
    return keyed_identity_hash(key, domain="ip", value=ip.strip() or "unknown")


def hash_device(key: bytes, device_fingerprint: str) -> str:
    return keyed_identity_hash(
        key,
        domain="device",
        value=device_fingerprint.strip() or "unknown",
    )


def hash_user_agent(key: bytes, user_agent: str) -> str:
    return keyed_identity_hash(key, domain="ua", value=user_agent.strip() or "unknown")
