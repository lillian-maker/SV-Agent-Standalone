"""Commit-free repository for platform_managed_credentials governance table (B4 / AD-6)."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.platform_credential_models import PlatformManagedCredentialRecord


class PlatformCredentialRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, provider_key: str) -> PlatformManagedCredentialRecord | None:
        return await self._session.scalar(
            select(PlatformManagedCredentialRecord).where(
                PlatformManagedCredentialRecord.provider_key == provider_key
            )
        )

    async def upsert(
        self,
        *,
        provider_key: str,
        base_url: str,
        model: str,
        encrypted_api_key: str,
        enabled: bool,
    ) -> PlatformManagedCredentialRecord:
        existing = await self.get(provider_key)
        now = datetime.now(UTC)
        if existing is None:
            record = PlatformManagedCredentialRecord(
                provider_key=provider_key,
                base_url=base_url,
                model=model,
                encrypted_api_key=encrypted_api_key,
                enabled=enabled,
                revision=1,
                updated_at=now,
            )
            self._session.add(record)
        else:
            existing.base_url = base_url
            existing.model = model
            existing.encrypted_api_key = encrypted_api_key
            existing.enabled = enabled
            existing.revision += 1
            existing.updated_at = now
            record = existing
        await self._session.flush()
        return record
