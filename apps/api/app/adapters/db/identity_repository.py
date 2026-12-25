from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import and_, delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.identity_models import (
    AccountDeletionTombstoneRecord,
    DesktopTokenRevocationRecord,
    ExternalIdentityRecord,
    IdentityAuditEventRecord,
    IdentityUserRecord,
)
from app.adapters.db.tenant_guard import SYSTEM_QUERY_EXECUTION_OPTION


class IdentityRepository:
    """Commit-free repository for global identity, revocation, tombstone & audit tables."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_user(self, user_id: str) -> IdentityUserRecord | None:
        return await self._session.scalar(
            select(IdentityUserRecord)
            .where(IdentityUserRecord.id == user_id)
            .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
        )

    async def find_users_by_email_hash(self, email_hash: str) -> list[IdentityUserRecord]:
        result = await self._session.scalars(
            select(IdentityUserRecord)
            .where(IdentityUserRecord.email_hash == email_hash)
            .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
        )
        return list(result)

    async def create_user(
        self,
        *,
        user_id: str,
        email_hash: str | None,
        phone_e164_hash: str | None,
    ) -> IdentityUserRecord:
        record = IdentityUserRecord(
            id=user_id,
            email_hash=email_hash,
            phone_e164_hash=phone_e164_hash,
            is_active=True,
            status="active",
        )
        self._session.add(record)
        await self._session.flush()
        return record

    async def mark_user_deleted(self, user_id: str) -> None:
        await self._session.execute(
            update(IdentityUserRecord)
            .where(IdentityUserRecord.id == user_id)
            .values(is_active=False, status="deleted", updated_at=datetime.now(UTC))
            .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
        )

    async def get_external_identity(
        self, issuer: str, subject: str
    ) -> ExternalIdentityRecord | None:
        return await self._session.scalar(
            select(ExternalIdentityRecord)
            .where(
                ExternalIdentityRecord.issuer == issuer,
                ExternalIdentityRecord.subject == subject,
            )
            .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
        )

    async def list_external_identities_for_user(
        self, user_id: str
    ) -> list[ExternalIdentityRecord]:
        result = await self._session.scalars(
            select(ExternalIdentityRecord)
            .where(ExternalIdentityRecord.user_id == user_id)
            .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
        )
        return list(result)

    async def create_external_identity(
        self,
        *,
        issuer: str,
        subject: str,
        subject_hash: str,
        user_id: str,
        identity_id: UUID | None = None,
    ) -> ExternalIdentityRecord:
        record = ExternalIdentityRecord(
            id=identity_id or uuid4(),
            issuer=issuer,
            subject=subject,
            subject_hash=subject_hash,
            user_id=user_id,
        )
        self._session.add(record)
        await self._session.flush()
        return record

    async def delete_external_identities_for_user(self, user_id: str) -> int:
        result = await self._session.execute(
            delete(ExternalIdentityRecord)
            .where(ExternalIdentityRecord.user_id == user_id)
            .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
        )
        return int(result.rowcount or 0)  # type: ignore[attr-defined]

    async def find_tombstone(
        self,
        *,
        user_id: str | None = None,
        issuer: str | None = None,
        subject_hash: str | None = None,
        email_hash: str | None = None,
    ) -> AccountDeletionTombstoneRecord | None:
        predicates = []
        if user_id:
            predicates.append(AccountDeletionTombstoneRecord.user_id == user_id)
        if issuer and subject_hash:
            predicates.append(
                and_(
                    AccountDeletionTombstoneRecord.issuer == issuer,
                    AccountDeletionTombstoneRecord.subject_hash == subject_hash,
                )
            )
        if email_hash:
            predicates.append(AccountDeletionTombstoneRecord.email_hash == email_hash)
        if not predicates:
            return None
        return await self._session.scalar(
            select(AccountDeletionTombstoneRecord)
            .where(or_(*predicates))
            .limit(1)
            .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
        )

    async def create_tombstone(
        self,
        *,
        user_id: str,
        issuer: str,
        subject_hash: str,
        email_hash: str | None,
        revoked_tokens_count: int = 0,
        tombstone_id: UUID | None = None,
    ) -> AccountDeletionTombstoneRecord:
        record = AccountDeletionTombstoneRecord(
            id=tombstone_id or uuid4(),
            user_id=user_id,
            issuer=issuer,
            subject_hash=subject_hash,
            email_hash=email_hash,
            reason="account_deleted",
            permanent=True,
            ignores_iat=True,
            revoke_before_identity_delete=True,
            revoked_tokens_count=revoked_tokens_count,
        )
        self._session.add(record)
        await self._session.flush()
        return record

    async def add_revocation(
        self,
        *,
        scope_type: str,
        reason: str,
        jti: str | None = None,
        user_id: str | None = None,
        issuer: str | None = None,
        subject_hash: str | None = None,
        revoked_before: datetime | None = None,
        expires_at: datetime | None = None,
        revocation_id: UUID | None = None,
    ) -> DesktopTokenRevocationRecord:
        record = DesktopTokenRevocationRecord(
            id=revocation_id or uuid4(),
            scope_type=scope_type,
            jti=jti,
            user_id=user_id,
            issuer=issuer,
            subject_hash=subject_hash,
            revoked_before=revoked_before,
            reason=reason,
            expires_at=expires_at,
        )
        self._session.add(record)
        await self._session.flush()
        return record

    async def find_active_revocation(
        self,
        *,
        jti: str | None,
        user_id: str | None,
        issuer: str | None,
        subject_hash: str | None,
        iat: float | None,
    ) -> DesktopTokenRevocationRecord | None:
        predicates = []
        if jti:
            predicates.append(
                and_(
                    DesktopTokenRevocationRecord.scope_type == "jti",
                    DesktopTokenRevocationRecord.jti == jti,
                )
            )
        if user_id:
            predicates.append(
                and_(
                    DesktopTokenRevocationRecord.scope_type == "user",
                    DesktopTokenRevocationRecord.user_id == user_id,
                )
            )
        if issuer and subject_hash:
            predicates.append(
                and_(
                    DesktopTokenRevocationRecord.scope_type == "subject",
                    DesktopTokenRevocationRecord.issuer == issuer,
                    DesktopTokenRevocationRecord.subject_hash == subject_hash,
                )
            )
        if not predicates:
            return None

        rows = list(
            await self._session.scalars(
                select(DesktopTokenRevocationRecord)
                .where(or_(*predicates))
                .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
            )
        )
        now = datetime.now(UTC)
        token_iat_dt = datetime.fromtimestamp(iat, tz=UTC) if iat is not None else None
        for row in rows:
            if row.expires_at is not None and row.expires_at < now:
                continue
            if row.scope_type == "jti":
                return row
            if row.reason == "account_deleted" or row.revoked_before is None:
                return row
            if token_iat_dt is None or token_iat_dt <= row.revoked_before:
                return row
        return None

    async def append_audit_event(
        self,
        *,
        event_type: str,
        issuer: str,
        sub_hash: str,
        email_verified: bool,
        account_id: UUID | None,
        ip_hash: str,
        device_hash: str,
        ua_hash: str,
        decision: str,
        reason: str,
        event_id: UUID | None = None,
    ) -> IdentityAuditEventRecord:
        record = IdentityAuditEventRecord(
            id=event_id or uuid4(),
            event_type=event_type,
            issuer=issuer,
            sub_hash=sub_hash,
            email_verified=email_verified,
            account_id=account_id,
            ip_hash=ip_hash,
            device_hash=device_hash,
            ua_hash=ua_hash,
            decision=decision,
            reason=reason,
        )
        self._session.add(record)
        await self._session.flush()
        return record
