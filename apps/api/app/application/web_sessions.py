"""Application service for server-side web BFF sessions (B1 / ADR 0018)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.identity_repository import IdentityRepository
from app.adapters.db.tenant_repository import TenantRepository
from app.adapters.db.web_session_models import WebSessionRecord
from app.adapters.db.web_session_repository import WebSessionRepository
from app.domain.identity.errors import IdentityAuthError
from app.domain.identity.hashing import sha256_subject_audit_hash
from app.domain.identity.models import AuditRequestContext
from app.domain.identity.web_session import (
    derive_csrf_token,
    generate_csrf_salt,
    generate_raw_session_id,
    hash_web_session_id,
    hash_web_session_id_candidates,
    verify_csrf_token,
)
from app.domain.tenancy.models import AuthenticatedPrincipal

_LAST_SEEN_TOUCH_INTERVAL_SECONDS = 60


@dataclass(frozen=True, slots=True)
class CreatedWebSession:
    record: WebSessionRecord
    raw_session_id: str


@dataclass(frozen=True, slots=True)
class VerifiedWebSession:
    record: WebSessionRecord
    principal: AuthenticatedPrincipal
    did_touch: bool


class WebSessionService:
    def __init__(
        self,
        *,
        secrets_list: Sequence[bytes],
        idle_ttl_seconds: int = 28800,
        absolute_ttl_seconds: int = 86400,
        max_concurrent: int = 5,
    ) -> None:
        self._secrets = tuple(secrets_list)
        self._idle_ttl_seconds = idle_ttl_seconds
        self._absolute_ttl_seconds = absolute_ttl_seconds
        self._max_concurrent = max_concurrent

    def _primary_secret(self) -> bytes:
        if not self._secrets:
            raise IdentityAuthError(
                status=503,
                code="WEB_AUTH_DISABLED",
                title="Web session secret missing",
                detail="Web session signing secret is not configured.",
            )
        return self._secrets[0]

    async def create_session(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        current_tenant_id: UUID,
        display_name: str,
        email_masked: str | None,
        auth_method: str,
        audit_ctx: AuditRequestContext,
        now: datetime | None = None,
        absolute_expires_at: datetime | None = None,
        emit_login_audit: bool = True,
    ) -> CreatedWebSession:
        current = now or datetime.now(UTC)
        primary_secret = self._primary_secret()
        repo = WebSessionRepository(session)

        # Enforce concurrent active session cap (evict oldest first).
        active = await repo.list_active_sessions_for_user(user_id, now=current)
        if len(active) >= self._max_concurrent:
            evict_count = len(active) - self._max_concurrent + 1
            for old in active[:evict_count]:
                await repo.revoke_session(
                    old.id,
                    now=current,
                    reason="concurrency_limit",
                )

        abs_exp = absolute_expires_at or (current + timedelta(seconds=self._absolute_ttl_seconds))
        idle_exp = min(current + timedelta(seconds=self._idle_ttl_seconds), abs_exp)
        raw_sid = generate_raw_session_id()
        record = await repo.create_session(
            session_id=uuid4(),
            session_id_hash=hash_web_session_id(primary_secret, raw_sid),
            user_id=user_id,
            current_tenant_id=current_tenant_id,
            csrf_salt=generate_csrf_salt(),
            display_name=display_name[:120],
            email_masked=email_masked,
            auth_method=auth_method,
            ip_hash=audit_ctx.ip_hash,
            ua_hash=audit_ctx.ua_hash,
            now=current,
            idle_expires_at=idle_exp,
            absolute_expires_at=abs_exp,
        )
        if emit_login_audit:
            await IdentityRepository(session).append_audit_event(
                event_type="web.session.login_succeeded",
                issuer=f"web:{auth_method}",
                sub_hash=sha256_subject_audit_hash(user_id),
                email_verified=email_masked is not None,
                account_id=current_tenant_id,
                ip_hash=audit_ctx.ip_hash,
                device_hash=audit_ctx.device_hash,
                ua_hash=audit_ctx.ua_hash,
                decision="linked",
                reason=auth_method,
            )
        return CreatedWebSession(record=record, raw_session_id=raw_sid)

    async def verify_session_cookie(
        self,
        session: AsyncSession,
        raw_sid: str,
        *,
        now: datetime | None = None,
    ) -> VerifiedWebSession:
        if not raw_sid or not raw_sid.strip() or not self._secrets:
            raise IdentityAuthError(
                status=401,
                code="WEB_SESSION_REQUIRED",
                title="Authentication required",
                detail="Please sign in to continue.",
            )
        current = now or datetime.now(UTC)
        sid_hashes = hash_web_session_id_candidates(self._secrets, raw_sid.strip())
        repo = WebSessionRepository(session)
        record = await repo.get_by_sid_hashes(sid_hashes)
        if record is None:
            raise IdentityAuthError(
                status=401,
                code="WEB_SESSION_REQUIRED",
                title="Authentication required",
                detail="Please sign in to continue.",
            )
        if record.revoked_at is not None:
            raise IdentityAuthError(
                status=401,
                code="WEB_SESSION_REVOKED",
                title="Session revoked",
                detail="Your session is no longer active. Please sign in again.",
                reason=record.revoked_reason or "session_revoked",
            )
        if current >= record.absolute_expires_at or current >= record.idle_expires_at:
            raise IdentityAuthError(
                status=401,
                code="WEB_SESSION_EXPIRED",
                title="Session expired",
                detail="Your session has expired. Please sign in again.",
            )

        id_repo = IdentityRepository(session)
        if await id_repo.find_tombstone(user_id=record.user_id) is not None:
            raise IdentityAuthError(
                status=401,
                code="WEB_SESSION_REVOKED",
                title="Session revoked",
                detail="This account has been deleted.",
                reason="account_deleted",
            )
        user = await id_repo.get_user(record.user_id)
        if user is None or not user.is_active or user.status != "active":
            raise IdentityAuthError(
                status=401,
                code="WEB_SESSION_REVOKED",
                title="Session revoked",
                detail="This account is no longer active.",
                reason="account_disabled",
            )

        did_touch = False
        if (current - record.last_seen_at).total_seconds() >= _LAST_SEEN_TOUCH_INTERVAL_SECONDS:
            new_idle = min(
                current + timedelta(seconds=self._idle_ttl_seconds),
                record.absolute_expires_at,
            )
            await repo.touch_session(record.id, now=current, idle_expires_at=new_idle)
            record.last_seen_at = current
            record.idle_expires_at = new_idle
            did_touch = True

        principal = AuthenticatedPrincipal(
            actor_id=record.user_id,
            auth_source="web_session",
            credential_tenant_id=record.current_tenant_id,
            user_id=record.user_id,
            jti=f"ws:{record.id}",
            iat=record.created_at.timestamp(),
            sub_audit_hash=sha256_subject_audit_hash(record.user_id),
            email_verified=record.email_masked is not None,
            session_id=record.id,
        )
        return VerifiedWebSession(record=record, principal=principal, did_touch=did_touch)

    async def verify_session_active_by_id(
        self,
        session: AsyncSession,
        session_id: UUID,
        *,
        now: datetime | None = None,
    ) -> bool:
        """Check whether a web session referenced by a v3 media ticket is still active."""
        current = now or datetime.now(UTC)
        record = await WebSessionRepository(session).get_by_id(session_id)
        if record is None or record.revoked_at is not None:
            return False
        return current < record.absolute_expires_at and current < record.idle_expires_at

    def get_csrf_token_for_session(self, record: WebSessionRecord) -> str:
        return derive_csrf_token(
            self._primary_secret(),
            session_id=record.id,
            csrf_salt=record.csrf_salt,
        )

    def check_csrf_token(self, record: WebSessionRecord, provided: str | None) -> bool:
        return verify_csrf_token(
            self._secrets,
            session_id=record.id,
            csrf_salt=record.csrf_salt,
            provided=provided,
        )

    async def switch_tenant_and_rotate(
        self,
        session: AsyncSession,
        *,
        current_session: WebSessionRecord,
        target_tenant_id: UUID,
        audit_ctx: AuditRequestContext,
        now: datetime | None = None,
    ) -> CreatedWebSession:
        current = now or datetime.now(UTC)
        tenant_repo = TenantRepository(session)
        membership = await tenant_repo.get_membership(target_tenant_id, current_session.user_id)
        if membership is None or membership.status != "active":
            raise IdentityAuthError(
                status=403,
                code="ACCOUNT_FORBIDDEN",
                title="Workspace access denied",
                detail="You do not have access to the selected workspace.",
            )
        tenant = await tenant_repo.get_tenant(target_tenant_id)
        if tenant is None or tenant.status != "active":
            raise IdentityAuthError(
                status=403,
                code="ACCOUNT_UNAVAILABLE",
                title="Workspace unavailable",
                detail="The selected workspace is unavailable.",
            )

        rotated = await self.create_session(
            session,
            user_id=current_session.user_id,
            current_tenant_id=target_tenant_id,
            display_name=current_session.display_name,
            email_masked=current_session.email_masked,
            auth_method=current_session.auth_method,
            audit_ctx=audit_ctx,
            now=current,
            absolute_expires_at=current_session.absolute_expires_at,
            emit_login_audit=False,
        )
        await WebSessionRepository(session).revoke_session(
            current_session.id,
            now=current,
            reason="tenant_switched_rotated",
            rotated_to_session_id=rotated.record.id,
        )
        await IdentityRepository(session).append_audit_event(
            event_type="web.session.tenant_switched",
            issuer=f"web:{current_session.auth_method}",
            sub_hash=sha256_subject_audit_hash(current_session.user_id),
            email_verified=current_session.email_masked is not None,
            account_id=target_tenant_id,
            ip_hash=audit_ctx.ip_hash,
            device_hash=audit_ctx.device_hash,
            ua_hash=audit_ctx.ua_hash,
            decision="linked",
            reason="tenant_switched",
        )
        return rotated

    async def logout(
        self,
        session: AsyncSession,
        *,
        current_session: WebSessionRecord,
        all_devices: bool,
        audit_ctx: AuditRequestContext,
        now: datetime | None = None,
    ) -> int:
        current = now or datetime.now(UTC)
        repo = WebSessionRepository(session)
        if all_devices:
            revoked = await repo.revoke_all_for_user(
                current_session.user_id,
                now=current,
                reason="logout_all",
            )
            event_type = "web.session.logged_out_all"
            reason = "logout_all"
        else:
            revoked = await repo.revoke_session(
                current_session.id,
                now=current,
                reason="logout",
            )
            event_type = "web.session.logged_out"
            reason = "logout"
        await IdentityRepository(session).append_audit_event(
            event_type=event_type,
            issuer=f"web:{current_session.auth_method}",
            sub_hash=sha256_subject_audit_hash(current_session.user_id),
            email_verified=current_session.email_masked is not None,
            account_id=current_session.current_tenant_id,
            ip_hash=audit_ctx.ip_hash,
            device_hash=audit_ctx.device_hash,
            ua_hash=audit_ctx.ua_hash,
            decision="revoked",
            reason=reason,
        )
        return revoked
