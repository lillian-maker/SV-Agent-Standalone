from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.tenant_guard import SYSTEM_QUERY_EXECUTION_OPTION
from app.adapters.db.web_session_models import (
    WebLaunchTicketRedemptionRecord,
    WebSessionRecord,
)


class WebSessionRepository:
    """Commit-free repository for server-side web sessions and ticket redemptions."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_session(
        self,
        *,
        session_id: UUID,
        session_id_hash: str,
        user_id: str,
        current_tenant_id: UUID,
        csrf_salt: str,
        display_name: str,
        email_masked: str | None,
        auth_method: str,
        ip_hash: str,
        ua_hash: str,
        now: datetime,
        idle_expires_at: datetime,
        absolute_expires_at: datetime,
    ) -> WebSessionRecord:
        record = WebSessionRecord(
            id=session_id,
            session_id_hash=session_id_hash,
            user_id=user_id,
            current_tenant_id=current_tenant_id,
            csrf_salt=csrf_salt,
            display_name=display_name,
            email_masked=email_masked,
            auth_method=auth_method,
            ip_hash=ip_hash,
            ua_hash=ua_hash,
            created_at=now,
            last_seen_at=now,
            idle_expires_at=idle_expires_at,
            absolute_expires_at=absolute_expires_at,
        )
        self._session.add(record)
        await self._session.flush()
        return record

    async def get_by_id(self, session_id: UUID) -> WebSessionRecord | None:
        return await self._session.scalar(
            select(WebSessionRecord)
            .where(WebSessionRecord.id == session_id)
            .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
        )

    async def get_by_sid_hashes(
        self, sid_hashes: Sequence[str]
    ) -> WebSessionRecord | None:
        if not sid_hashes:
            return None
        return await self._session.scalar(
            select(WebSessionRecord)
            .where(WebSessionRecord.session_id_hash.in_(tuple(sid_hashes)))
            .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
        )

    async def list_active_sessions_for_user(
        self, user_id: str, *, now: datetime
    ) -> list[WebSessionRecord]:
        result = await self._session.scalars(
            select(WebSessionRecord)
            .where(
                WebSessionRecord.user_id == user_id,
                WebSessionRecord.revoked_at.is_(None),
                WebSessionRecord.absolute_expires_at > now,
                WebSessionRecord.idle_expires_at > now,
            )
            .order_by(WebSessionRecord.last_seen_at.asc(), WebSessionRecord.created_at.asc())
            .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
        )
        return list(result)

    async def touch_session(
        self,
        session_id: UUID,
        *,
        now: datetime,
        idle_expires_at: datetime,
    ) -> None:
        await self._session.execute(
            update(WebSessionRecord)
            .where(WebSessionRecord.id == session_id)
            .values(last_seen_at=now, idle_expires_at=idle_expires_at)
            .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
        )

    async def revoke_session(
        self,
        session_id: UUID,
        *,
        now: datetime,
        reason: str,
        rotated_to_session_id: UUID | None = None,
    ) -> int:
        result = await self._session.execute(
            update(WebSessionRecord)
            .where(
                WebSessionRecord.id == session_id,
                WebSessionRecord.revoked_at.is_(None),
            )
            .values(
                revoked_at=now,
                revoked_reason=reason,
                rotated_to_session_id=rotated_to_session_id,
            )
            .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
        )
        return int(result.rowcount or 0)  # type: ignore[attr-defined]

    async def revoke_all_for_user(
        self,
        user_id: str,
        *,
        now: datetime,
        reason: str,
    ) -> int:
        result = await self._session.execute(
            update(WebSessionRecord)
            .where(
                WebSessionRecord.user_id == user_id,
                WebSessionRecord.revoked_at.is_(None),
            )
            .values(revoked_at=now, revoked_reason=reason)
            .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
        )
        return int(result.rowcount or 0)  # type: ignore[attr-defined]

    async def record_ticket_redemption(
        self,
        *,
        issuer: str,
        audience: str,
        jti_hash: str,
        user_id: str,
        tenant_id: UUID,
        ticket_expires_at: datetime,
        redeemed_at: datetime,
    ) -> WebLaunchTicketRedemptionRecord:
        record = WebLaunchTicketRedemptionRecord(
            id=uuid4(),
            issuer=issuer,
            audience=audience,
            jti_hash=jti_hash,
            user_id=user_id,
            tenant_id=tenant_id,
            ticket_expires_at=ticket_expires_at,
            redeemed_at=redeemed_at,
        )
        self._session.add(record)
        await self._session.flush()
        return record
