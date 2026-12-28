"""Non-production fake Store MCP API key registry service (no HTTP routes)."""

from __future__ import annotations

import secrets
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.identity_repository import IdentityRepository
from app.adapters.db.tenant_guard import tenant_scope
from app.domain.identity.hashing import resolve_identity_hash_key
from app.settings import Settings

from .auth import hash_store_api_key
from .models import McpApiKeyRecord
from .repository import McpCredentialRepository

ALLOWED_MCP_KEY_PURPOSES: frozenset[str] = frozenset(
    {"external_ai_tool", "automation", "headless_executor", "internal_ops"}
)


@dataclass(frozen=True, slots=True)
class IssuedStoreKey:
    key_id: str
    raw_secret: str
    key_prefix: str
    record: McpApiKeyRecord


class StoreKeyRegistryPort(Protocol):
    async def issue_key(
        self,
        *,
        tenant_id: UUID,
        created_by: str,
        purpose: str,
        scopes: Sequence[str],
        monthly_credit_budget: int,
        single_run_cap: int,
        read_only_cap: bool = False,
        billing_account_id: UUID | None = None,
        ttl_seconds: int | None = None,
    ) -> IssuedStoreKey: ...

    async def revoke_key(
        self,
        key_id: str,
        *,
        reason: str,
    ) -> McpApiKeyRecord | None: ...


class FakeStoreKeyRegistryService:
    """Dev/test-only fake Store key issuance & immediate revocation service.

    Strictly blocked in `production` or when `mcp_fake_store_registry_enabled` is False.
    Plaintext secret is returned ONLY once from `issue_key` and never persisted.
    """

    def __init__(self, session: AsyncSession, cfg: Settings) -> None:
        self._session = session
        self._cfg = cfg

    def _require_non_prod_enabled(self) -> None:
        if self._cfg.environment == "production":
            raise RuntimeError(
                "FakeStoreKeyRegistryService is forbidden in production."
            )
        if not self._cfg.mcp_fake_store_registry_enabled:
            raise RuntimeError(
                "FakeStoreKeyRegistryService requires REM_MCP_FAKE_STORE_REGISTRY_ENABLED=true."
            )

    async def issue_key(
        self,
        *,
        tenant_id: UUID,
        created_by: str,
        purpose: str,
        scopes: Sequence[str] = ("store.mcp",),
        monthly_credit_budget: int = 500,
        single_run_cap: int = 500,
        read_only_cap: bool = False,
        billing_account_id: UUID | None = None,
        ttl_seconds: int | None = None,
    ) -> IssuedStoreKey:
        self._require_non_prod_enabled()
        if purpose not in ALLOWED_MCP_KEY_PURPOSES:
            raise ValueError(f"Unsupported MCP key purpose: {purpose!r}")
        if not created_by.strip():
            raise ValueError("created_by is required")

        now = datetime.now(UTC)
        key_id = f"k_{secrets.token_hex(8)}"
        raw_secret = f"sv_mcp_{secrets.token_urlsafe(32)}"
        key_prefix = raw_secret[:14]
        key_hash = hash_store_api_key(resolve_identity_hash_key(self._cfg), raw_secret)
        expires_at = now + timedelta(seconds=ttl_seconds) if ttl_seconds is not None else None

        record = McpApiKeyRecord(
            id=uuid4(),
            key_id=key_id,
            key_hash=key_hash,
            key_prefix=key_prefix,
            tenant_id=tenant_id,
            billing_account_id=billing_account_id,
            created_by=created_by.strip(),
            purpose=purpose,
            scopes=list(scopes),
            read_only_cap=read_only_cap,
            monthly_credit_budget=monthly_credit_budget,
            single_run_cap=single_run_cap,
            source="dev_fake_store",
            revoked_at=None,
            revoked_reason=None,
            expires_at=expires_at,
            created_at=now,
            updated_at=now,
        )
        with tenant_scope(tenant_id):
            await McpCredentialRepository(self._session).add_key(record)
        return IssuedStoreKey(
            key_id=key_id,
            raw_secret=raw_secret,
            key_prefix=key_prefix,
            record=record,
        )

    async def revoke_key(
        self,
        key_id: str,
        *,
        reason: str = "operator_revoked",
    ) -> McpApiKeyRecord | None:
        self._require_non_prod_enabled()
        now = datetime.now(UTC)
        cred_repo = McpCredentialRepository(self._session)
        existing = await cred_repo.get_by_key_id_system(key_id)
        if existing is None:
            return None
        with tenant_scope(existing.tenant_id):
            rec = await cred_repo.revoke_key(
                key_id,
                reason=reason,
                now=now,
            )
            if rec is None:
                return None
            await IdentityRepository(self._session).add_revocation(
                scope_type="jti",
                jti=rec.key_id,
                reason=reason[:128],
            )
        return rec
