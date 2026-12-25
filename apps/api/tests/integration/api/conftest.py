import ipaddress
from collections.abc import AsyncIterator
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.connectors.ssrf import SsrfGuard
from app.adapters.db.session import get_db_session
from app.adapters.identity.rate_limiter import InMemoryProvisioningRateLimiter
from app.api.routes.product_imports import get_ssrf_guard
from app.domain.identity.hashing import hash_email, hash_subject_lookup
from app.main import create_app
from app.settings import settings
from tests.helpers.local_oidc import LocalTestOidcIssuer
from tests.integration.conftest import SYNTHETIC_TEST_TENANT_ID

TEST_ACCESS_TOKEN = "test-access-token"
TEST_SETTINGS_WRITE_TOKEN = "test-settings-write-token"
TEST_IDENTITY_HASH_KEY = "test-identity-hash-key-for-integration-suite"
TEST_RESOURCE_TICKET_SECRET = "test-resource-ticket-secret-for-integration-suite"
TEST_USER_ID = "usr-synthetic-api-test"
TEST_SUB = "sub-synthetic-api-test"
TEST_EMAIL = "api-test@example.test"
TEST_BILLING_ACCOUNT_ID = UUID("11111111-1111-4111-8111-111111111112")


async def seed_bearer_identity(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    billing_account_id: UUID,
    user_id: str,
    issuer: str,
    subject: str,
    email: str,
    role: str = "owner",
    hash_key: bytes,
    tenant_name: str = "Synthetic Test Tenant",
    tenant_status: str = "active",
    membership_status: str = "active",
) -> None:
    await session.execute(
        text(
            """
            INSERT INTO tenants (id, kind, name, status, billing_account_id)
            VALUES (:tid, 'organization', :name, :status, :bid)
            ON CONFLICT (id) DO UPDATE
            SET billing_account_id = EXCLUDED.billing_account_id,
                status = EXCLUDED.status
            """
        ),
        {
            "tid": tenant_id,
            "name": tenant_name,
            "status": tenant_status,
            "bid": billing_account_id,
        },
    )
    await session.execute(
        text(
            """
            INSERT INTO identity_users (id, email_hash, is_active, status)
            VALUES (:uid, :email_hash, true, 'active')
            ON CONFLICT (id) DO NOTHING
            """
        ),
        {"uid": user_id, "email_hash": hash_email(hash_key, email)},
    )
    await session.execute(
        text(
            """
            INSERT INTO external_identities (id, issuer, subject, subject_hash, user_id)
            VALUES (:id, :issuer, :subject, :subject_hash, :uid)
            ON CONFLICT (issuer, subject) DO NOTHING
            """
        ),
        {
            "id": uuid4(),
            "issuer": issuer,
            "subject": subject,
            "subject_hash": hash_subject_lookup(hash_key, issuer, subject),
            "uid": user_id,
        },
    )
    await session.execute(
        text(
            """
            INSERT INTO tenant_memberships (id, tenant_id, user_id, role, status)
            VALUES (:id, :tid, :uid, :role, :status)
            ON CONFLICT (tenant_id, user_id) DO UPDATE
            SET role = EXCLUDED.role,
                status = EXCLUDED.status
            """
        ),
        {
            "id": uuid4(),
            "tid": tenant_id,
            "uid": user_id,
            "role": role,
            "status": membership_status,
        },
    )
    await session.flush()


@pytest.fixture
def oidc_issuer() -> LocalTestOidcIssuer:
    return LocalTestOidcIssuer()


@pytest.fixture
async def client(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    oidc_issuer: LocalTestOidcIssuer,
) -> AsyncIterator[AsyncClient]:
    hash_key = TEST_IDENTITY_HASH_KEY.encode("utf-8")
    monkeypatch.setattr(settings, "environment", "test")
    monkeypatch.setattr(settings, "break_glass_access_enabled", False)
    monkeypatch.setattr(settings, "sage_desktop_oidc_issuer", oidc_issuer.issuer)
    monkeypatch.setattr(settings, "sage_desktop_oidc_jwks_uri", oidc_issuer.jwks_uri)
    monkeypatch.setattr(settings, "sage_desktop_oidc_audience", oidc_issuer.audience)
    monkeypatch.setattr(settings, "sage_desktop_oidc_client_id", None)
    monkeypatch.setattr(settings, "sage_governance_write_transition_enabled", False)
    monkeypatch.setattr(settings, "identity_hash_key", SecretStr(TEST_IDENTITY_HASH_KEY))
    monkeypatch.setattr(
        settings,
        "resource_ticket_secret",
        SecretStr(TEST_RESOURCE_TICKET_SECRET),
    )
    monkeypatch.setattr(settings, "resource_ticket_secret_previous", None)
    monkeypatch.setattr(settings, "access_token", SecretStr(TEST_ACCESS_TOKEN))
    monkeypatch.setattr(settings, "access_token_previous", None)
    monkeypatch.setattr(settings, "access_token_tenant_id", str(SYNTHETIC_TEST_TENANT_ID))
    monkeypatch.setattr(settings, "access_token_tenant_map", None)
    if settings.settings_write_token is None:
        monkeypatch.setattr(settings, "settings_write_token", SecretStr(TEST_SETTINGS_WRITE_TOKEN))
    monkeypatch.setattr(settings, "settings_write_token_previous", None)

    request_session_factory = async_sessionmaker(
        bind=db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    # Seed on a separate savepoint session so db_session itself stays clean for
    # tests that open `async with db_session.begin():`.
    async with request_session_factory() as seed_session:
        await seed_bearer_identity(
            seed_session,
            tenant_id=SYNTHETIC_TEST_TENANT_ID,
            billing_account_id=TEST_BILLING_ACCOUNT_ID,
            user_id=TEST_USER_ID,
            issuer=oidc_issuer.issuer,
            subject=TEST_SUB,
            email=TEST_EMAIL,
            role="owner",
            hash_key=hash_key,
        )
        await seed_session.commit()
    bearer_jwt = oidc_issuer.sign(sub=TEST_SUB, email=TEST_EMAIL, email_verified=True)

    app = create_app()
    app.state.jwks_client = oidc_issuer.build_jwks_client()
    app.state.provisioning_rate_limiter = InMemoryProvisioningRateLimiter()

    async def override_session() -> AsyncIterator[AsyncSession]:
        async with request_session_factory() as request_session:
            yield request_session

    class StaticResolver:
        async def resolve(self, host: str) -> tuple[str, ...]:
            try:
                return (str(ipaddress.ip_address(host)),)
            except ValueError:
                pass
            return ("93.184.216.34",)

    app.dependency_overrides[get_db_session] = override_session
    app.dependency_overrides[get_ssrf_guard] = lambda: SsrfGuard(StaticResolver())
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={
            "Authorization": f"Bearer {bearer_jwt}",
            "X-Billing-Account": str(TEST_BILLING_ACCOUNT_ID),
        },
    ) as api_client:
        yield api_client
