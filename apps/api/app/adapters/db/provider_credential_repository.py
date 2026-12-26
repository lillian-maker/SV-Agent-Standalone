from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.provider_credential_models import ProviderCredentialRecord
from app.adapters.db.tenant_guard import resolve_session_tenant


class ProviderCredentialRepository:
    def __init__(self, session: AsyncSession, *, tenant_id: UUID | None = None) -> None:
        self._session = session
        self._tenant_id = resolve_session_tenant(session, tenant_id)

    @property
    def tenant_id(self) -> UUID:
        return self._tenant_id

    async def list(self) -> list[ProviderCredentialRecord]:
        result = await self._session.execute(
            select(ProviderCredentialRecord)
            .where(ProviderCredentialRecord.tenant_id == self._tenant_id)
            .order_by(ProviderCredentialRecord.provider_key)
        )
        return list(result.scalars())

    async def get(self, provider_key: str) -> ProviderCredentialRecord | None:
        result = await self._session.execute(
            select(ProviderCredentialRecord).where(
                ProviderCredentialRecord.tenant_id == self._tenant_id,
                ProviderCredentialRecord.provider_key == provider_key,
            )
        )
        return result.scalar_one_or_none()

    async def get_for_update(self, provider_key: str) -> ProviderCredentialRecord | None:
        result = await self._session.execute(
            select(ProviderCredentialRecord)
            .where(
                ProviderCredentialRecord.tenant_id == self._tenant_id,
                ProviderCredentialRecord.provider_key == provider_key,
            )
            .with_for_update()
        )
        return result.scalar_one_or_none()

    async def upsert(
        self,
        *,
        provider_key: str,
        base_url: str,
        model: str,
        encrypted_api_key: str,
        key_last4: str,
        enabled: bool,
    ) -> ProviderCredentialRecord:
        now = datetime.now(UTC)
        record = await self.get_for_update(provider_key)
        if record is None:
            record = ProviderCredentialRecord(
                tenant_id=self._tenant_id,
                provider_key=provider_key,
                base_url=base_url,
                model=model,
                encrypted_api_key=encrypted_api_key,
                key_last4=key_last4,
                enabled=enabled,
                revision=1,
                created_at=now,
                updated_at=now,
            )
            self._session.add(record)
        else:
            record.base_url = base_url
            record.model = model
            record.encrypted_api_key = encrypted_api_key
            record.key_last4 = key_last4
            record.enabled = enabled
            record.revision += 1
            record.updated_at = now
        await self._session.flush()
        return record

    async def delete(self, provider_key: str) -> bool:
        record = await self.get_for_update(provider_key)
        if record is None:
            return False
        await self._session.delete(record)
        await self._session.flush()
        return True
