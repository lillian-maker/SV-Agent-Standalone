"""Idempotently ensure the configured development/E2E tenant and identity rows exist.

Used only by local/E2E compose migrate commands; does not reference the fixed
legacy backfill UUID.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

DEFAULT_DEV_USER_ID = "dev-e2e-user"
DEFAULT_DEV_ISSUER = "http://dev-oidc:8090"
DEFAULT_DEV_SUBJECT = "dev-e2e-sub"
DEFAULT_DEV_EMAIL = "dev-e2e@example.test"


def _hmac_hash(key: bytes, domain: str, value: str) -> str:
    return hmac.new(key, f"{domain}:{value}".encode(), hashlib.sha256).hexdigest()


async def ensure_tenant(
    database_url: str,
    tenant_id: UUID,
    *,
    name: str,
    billing_account_id: UUID | None = None,
    issuer: str | None = None,
    subject: str | None = None,
    user_id: str = DEFAULT_DEV_USER_ID,
    email: str = DEFAULT_DEV_EMAIL,
    hash_key: bytes | None = None,
) -> None:
    effective_billing_id = billing_account_id or tenant_id
    effective_issuer = (issuer or DEFAULT_DEV_ISSUER).strip()
    effective_subject = (subject or DEFAULT_DEV_SUBJECT).strip()
    effective_key = hash_key or b"local-dev-identity-hash-key-not-for-prod"

    email_hash = _hmac_hash(effective_key, "email", email.strip().lower())
    subject_hash = _hmac_hash(
        effective_key,
        "subject",
        f"{effective_issuer}\n{effective_subject}",
    )

    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    """
                    INSERT INTO tenants (id, kind, name, status, billing_account_id)
                    VALUES (:tid, 'organization', :name, 'active', :bid)
                    ON CONFLICT (id) DO UPDATE
                    SET billing_account_id = COALESCE(
                        tenants.billing_account_id,
                        EXCLUDED.billing_account_id
                    )
                    """
                ),
                {"tid": str(tenant_id), "name": name, "bid": str(effective_billing_id)},
            )
            await conn.execute(
                text(
                    """
                    INSERT INTO identity_users (id, email_hash, is_active, status)
                    VALUES (:uid, :email_hash, true, 'active')
                    ON CONFLICT (id) DO NOTHING
                    """
                ),
                {"uid": user_id, "email_hash": email_hash},
            )
            await conn.execute(
                text(
                    """
                    INSERT INTO external_identities (id, issuer, subject, subject_hash, user_id)
                    VALUES (:id, :issuer, :subject, :subject_hash, :uid)
                    ON CONFLICT (issuer, subject) DO NOTHING
                    """
                ),
                {
                    "id": str(uuid4()),
                    "issuer": effective_issuer,
                    "subject": effective_subject,
                    "subject_hash": subject_hash,
                    "uid": user_id,
                },
            )
            await conn.execute(
                text(
                    """
                    INSERT INTO tenant_memberships (id, tenant_id, user_id, role, status)
                    VALUES (:id, :tid, :uid, 'owner', 'active')
                    ON CONFLICT (tenant_id, user_id) DO NOTHING
                    """
                ),
                {
                    "id": str(uuid4()),
                    "tid": str(tenant_id),
                    "uid": user_id,
                },
            )
    finally:
        await engine.dispose()


def main() -> int:
    database_url = os.environ.get("REM_DATABASE_URL", "").strip()
    raw_tenant_id = os.environ.get("REM_ACCESS_TOKEN_TENANT_ID", "").strip()
    if not database_url:
        raise SystemExit("REM_DATABASE_URL is required.")
    if not raw_tenant_id:
        raise SystemExit("REM_ACCESS_TOKEN_TENANT_ID is required.")
    tenant_id = UUID(raw_tenant_id)
    raw_billing = os.environ.get("DEV_BILLING_ACCOUNT_ID", "").strip()
    billing_id = UUID(raw_billing) if raw_billing else tenant_id
    issuer = os.environ.get("REM_SAGE_DESKTOP_OIDC_ISSUER", DEFAULT_DEV_ISSUER).strip()
    raw_hash_key = os.environ.get("REM_IDENTITY_HASH_KEY", "").strip()
    hash_key = raw_hash_key.encode("utf-8") if raw_hash_key else None
    asyncio.run(
        ensure_tenant(
            database_url,
            tenant_id,
            name="Local Development Workspace",
            billing_account_id=billing_id,
            issuer=issuer or DEFAULT_DEV_ISSUER,
            hash_key=hash_key,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
