"""Identity resolution, D-69 silent provisioning, instant revocation & D-88.3 erasure.

Privacy and hashing contract:
- Audit `sub_hash` uses SHA-256 of the raw subject (desktop-identity-provisioning-v1.md:L82).
- `email_hash`, `phone_e164_hash`, `subject_hash` (tombstones/revocations/lookups),
  `ip_hash`, `device_hash`, `ua_hash` use keyed HMAC-SHA256 (`REM_IDENTITY_HASH_KEY`).
- Raw `subject` never enters business tables, audit events, logs, or API responses.

Billing account provisioning provenance (Additional Constraint #1):
- `sage-identity-provisioning-v1.schema.json:$defs.IdpClaims` sets
  `additionalProperties: false` without a `billing_account_id` claim; Store creates
  personal `BillingAccount(kind=personal)` alongside `Tenant(kind=personal)` in the
  same transaction (`desktop-identity-provisioning-v1.md:L23-L24,L38,L120`).
- Therefore, if a verified JWT carries an explicit `billing_account_id` UUID claim,
  we honor it verbatim; otherwise we generate a local `uuid4()` and record the
  migration path in ADR 0013.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.identity_repository import IdentityRepository
from app.adapters.db.tenant_repository import TenantRepository
from app.adapters.identity.rate_limiter import ProvisioningRateLimiter
from app.domain.identity.errors import IdentityAuthError
from app.domain.identity.hashing import (
    hash_email,
    hash_phone_e164,
    hash_subject_lookup,
    sha256_subject_audit_hash,
)
from app.domain.identity.models import AuditRequestContext, VerifiedBearerClaims
from app.domain.identity.web_session import (
    VerifiedLaunchTicket,
    VerifiedWebIdTokenClaims,
)
from app.domain.tenancy import AuthenticatedPrincipal


def _tombstone_revoked_error() -> IdentityAuthError:
    return IdentityAuthError(
        status=401,
        code="desktop-token-revoked",
        title="Token revoked",
        detail="This account has been deleted and its tokens are permanently revoked.",
        reason="account_deleted",
    )


def _token_revoked_error(reason: str) -> IdentityAuthError:
    return IdentityAuthError(
        status=401,
        code="desktop-token-revoked",
        title="Token revoked",
        detail="This token or session has been revoked.",
        reason=reason,
    )


class IdentityService:
    def __init__(self, *, hash_key: bytes) -> None:
        self._hash_key = hash_key

    async def verify_not_revoked_or_deleted(
        self,
        session: AsyncSession,
        *,
        user_id: str | None,
        issuer: str | None,
        subject_hash: str | None,
        jti: str | None,
        iat: float | None,
        email_hash: str | None = None,
    ) -> None:
        repo = IdentityRepository(session)
        tombstone = await repo.find_tombstone(
            user_id=user_id,
            issuer=issuer,
            subject_hash=subject_hash,
            email_hash=email_hash,
        )
        if tombstone is not None:
            # D-88.3: permanent tombstone ignores JWT `iat` and `revoked_before`.
            raise _tombstone_revoked_error()

        revocation = await repo.find_active_revocation(
            jti=jti,
            user_id=user_id,
            issuer=issuer,
            subject_hash=subject_hash,
            iat=iat,
        )
        if revocation is not None:
            raise _token_revoked_error(revocation.reason)

    async def authenticate_bearer_claims(
        self,
        session: AsyncSession,
        claims: VerifiedBearerClaims,
        *,
        audit_ctx: AuditRequestContext,
        rate_limiter: ProvisioningRateLimiter,
    ) -> tuple[AuthenticatedPrincipal, bool]:
        """Resolve verified JWT claims to an `AuthenticatedPrincipal`.

        Returns ``(principal, did_write)`` so callers can manage explicit transaction
        commit/rollback before handing control to route handlers.
        """
        repo = IdentityRepository(session)
        subject_hash = hash_subject_lookup(self._hash_key, claims.issuer, claims.subject)
        sub_audit_hash = sha256_subject_audit_hash(claims.subject)
        email_hash = (
            hash_email(self._hash_key, claims.email)
            if claims.email_verified and claims.email
            else None
        )
        phone_hash = (
            hash_phone_e164(self._hash_key, claims.phone_number_e164)
            if claims.phone_number_verified and claims.phone_number_e164
            else None
        )

        # 1. D-88.3: Permanent tombstone check ALWAYS runs first (ignores iat).
        tombstone = await repo.find_tombstone(
            issuer=claims.issuer,
            subject_hash=subject_hash,
            email_hash=email_hash,
        )
        if tombstone is not None:
            raise _tombstone_revoked_error()

        # 2. Look up existing (issuer, subject) mapping (linked steady read consumes zero quota).
        ext = await repo.get_external_identity(claims.issuer, claims.subject)
        if ext is not None:
            user = await repo.get_user(ext.user_id)
            if user is None:
                raise _tombstone_revoked_error()
            await self.verify_not_revoked_or_deleted(
                session,
                user_id=user.id,
                issuer=claims.issuer,
                subject_hash=subject_hash,
                jti=claims.jti,
                iat=claims.iat,
                email_hash=email_hash,
            )
            if user.status == "deleted":
                raise _tombstone_revoked_error()
            if not user.is_active or user.status != "active":
                raise IdentityAuthError(
                    status=403,
                    code="desktop-account-disabled",
                    title="Account disabled",
                    detail="This account is disabled.",
                )
            return (
                AuthenticatedPrincipal(
                    actor_id=user.id,
                    auth_source="oidc_bearer",
                    user_id=user.id,
                    scopes=claims.scopes,
                    jti=claims.jti,
                    iat=claims.iat,
                    billing_account_id_claim=claims.billing_account_id,
                    tenant_id_claim=claims.tenant_id,
                    issuer=claims.issuer,
                    subject_hash=subject_hash,
                    sub_audit_hash=sub_audit_hash,
                    email_verified=claims.email_verified,
                ),
                False,
            )

        # Check subject/jti revocations even when unlinked.
        revocation = await repo.find_active_revocation(
            jti=claims.jti,
            user_id=None,
            issuer=claims.issuer,
            subject_hash=subject_hash,
            iat=claims.iat,
        )
        if revocation is not None:
            raise _token_revoked_error(revocation.reason)

        # 3. D-69 anti-abuse rate limit (applies only to unlinked provisioning attempts).
        rate_decision = await rate_limiter.check_and_consume(
            audit_ctx.ip_hash,
            audit_ctx.device_hash,
        )
        if not rate_decision.allowed:
            await repo.append_audit_event(
                event_type="desktop.identity.rate_limited",
                issuer=claims.issuer,
                sub_hash=sub_audit_hash,
                email_verified=claims.email_verified,
                account_id=None,
                ip_hash=audit_ctx.ip_hash,
                device_hash=audit_ctx.device_hash,
                ua_hash=audit_ctx.ua_hash,
                decision="rate_limited",
                reason=rate_decision.reason or "rate_limited",
            )
            retry_after = rate_decision.retry_after_seconds or 60
            raise IdentityAuthError(
                status=429,
                code="PROVISIONING_RATE_LIMITED",
                title="Provisioning rate limited",
                detail="Too many unlinked sign-in attempts. Please try again later.",
                headers={"Retry-After": str(retry_after)},
            )

        # 4. D-88.3 / XREPO-03: Strict email_verified=true only (phone-only rejected).
        if not claims.email_verified or not email_hash:
            await repo.append_audit_event(
                event_type="desktop.identity.browser_first_fallback",
                issuer=claims.issuer,
                sub_hash=sub_audit_hash,
                email_verified=claims.email_verified,
                account_id=None,
                ip_hash=audit_ctx.ip_hash,
                device_hash=audit_ctx.device_hash,
                ua_hash=audit_ctx.ua_hash,
                decision="browser_first",
                reason="email_not_verified",
            )
            raise IdentityAuthError(
                status=403,
                code="desktop-account-not-linked",
                title="Account not linked",
                detail="A verified email address is required for silent provisioning.",
            )

        # 5. Match existing user by verified email_hash (optional phone auxiliary confirmation).
        candidates = await repo.find_users_by_email_hash(email_hash)
        if len(candidates) > 1 and phone_hash is not None:
            narrowed = [c for c in candidates if c.phone_e164_hash == phone_hash]
            if len(narrowed) == 1:
                candidates = narrowed

        if len(candidates) > 1:
            await repo.append_audit_event(
                event_type="desktop.identity.browser_first_fallback",
                issuer=claims.issuer,
                sub_hash=sub_audit_hash,
                email_verified=claims.email_verified,
                account_id=None,
                ip_hash=audit_ctx.ip_hash,
                device_hash=audit_ctx.device_hash,
                ua_hash=audit_ctx.ua_hash,
                decision="refused",
                reason="ambiguous_email_match",
            )
            raise IdentityAuthError(
                status=403,
                code="desktop-account-ambiguous",
                title="Account ambiguous",
                detail="Multiple accounts match this verified email address.",
            )

        if len(candidates) == 1:
            existing_user = candidates[0]
            if (
                existing_user.status == "deleted"
                or await repo.find_tombstone(user_id=existing_user.id) is not None
            ):
                raise _tombstone_revoked_error()
            if not existing_user.is_active or existing_user.status != "active":
                raise IdentityAuthError(
                    status=403,
                    code="desktop-account-disabled",
                    title="Account disabled",
                    detail="The matched account is disabled.",
                )
            try:
                async with session.begin_nested():
                    await repo.create_external_identity(
                        issuer=claims.issuer,
                        subject=claims.subject,
                        subject_hash=subject_hash,
                        user_id=existing_user.id,
                    )
            except IntegrityError:
                reread = await repo.get_external_identity(claims.issuer, claims.subject)
                if reread is None:
                    raise
                user_id = reread.user_id
            else:
                user_id = existing_user.id
                await repo.append_audit_event(
                    event_type="desktop.identity.linked_existing",
                    issuer=claims.issuer,
                    sub_hash=sub_audit_hash,
                    email_verified=claims.email_verified,
                    account_id=claims.billing_account_id,
                    ip_hash=audit_ctx.ip_hash,
                    device_hash=audit_ctx.device_hash,
                    ua_hash=audit_ctx.ua_hash,
                    decision="linked",
                    reason="verified_email_match",
                )
            return (
                AuthenticatedPrincipal(
                    actor_id=user_id,
                    auth_source="oidc_bearer",
                    user_id=user_id,
                    scopes=claims.scopes,
                    jti=claims.jti,
                    iat=claims.iat,
                    billing_account_id_claim=claims.billing_account_id,
                    tenant_id_claim=claims.tenant_id,
                    issuer=claims.issuer,
                    subject_hash=subject_hash,
                    sub_audit_hash=sub_audit_hash,
                    email_verified=claims.email_verified,
                ),
                True,
            )

        # 6. Zero matches: atomically create user + personal Tenant + owner membership + ext identity.
        new_user_id = f"usr-{uuid4()}"
        personal_tenant_id = uuid4()
        billing_account_id: UUID = claims.billing_account_id or uuid4()

        tenant_repo = TenantRepository(session)
        await repo.create_user(
            user_id=new_user_id,
            email_hash=email_hash,
            phone_e164_hash=phone_hash,
        )
        await tenant_repo.create_tenant(
            tenant_id=personal_tenant_id,
            kind="personal",
            name="Personal Workspace",
            status="active",
            billing_account_id=billing_account_id,
        )
        await tenant_repo.add_membership(
            membership_id=uuid4(),
            tenant_id=personal_tenant_id,
            user_id=new_user_id,
            role="owner",
            status="active",
        )
        await repo.create_external_identity(
            issuer=claims.issuer,
            subject=claims.subject,
            subject_hash=subject_hash,
            user_id=new_user_id,
        )
        await repo.append_audit_event(
            event_type="desktop.identity.auto_provisioned",
            issuer=claims.issuer,
            sub_hash=sub_audit_hash,
            email_verified=claims.email_verified,
            account_id=billing_account_id,
            ip_hash=audit_ctx.ip_hash,
            device_hash=audit_ctx.device_hash,
            ua_hash=audit_ctx.ua_hash,
            decision="provisioned",
            reason="verified_email_first_login",
        )
        return (
            AuthenticatedPrincipal(
                actor_id=new_user_id,
                auth_source="oidc_bearer",
                user_id=new_user_id,
                scopes=claims.scopes,
                jti=claims.jti,
                iat=claims.iat,
                billing_account_id_claim=claims.billing_account_id,
                tenant_id_claim=claims.tenant_id,
                issuer=claims.issuer,
                subject_hash=subject_hash,
                sub_audit_hash=sub_audit_hash,
                email_verified=claims.email_verified,
            ),
            True,
        )

    async def revoke_session(
        self,
        session: AsyncSession,
        principal: AuthenticatedPrincipal,
        *,
        revoke_all: bool = False,
        reason: str = "session_revoked",
        audit_ctx: AuditRequestContext,
    ) -> UUID:
        repo = IdentityRepository(session)
        now = datetime.now(UTC)
        if not revoke_all and principal.jti:
            rec = await repo.add_revocation(
                scope_type="jti",
                jti=principal.jti,
                user_id=principal.user_id,
                reason=reason,
            )
        else:
            rec = await repo.add_revocation(
                scope_type="user",
                user_id=principal.user_id,
                revoked_before=now,
                reason=reason,
            )
            if principal.issuer and principal.subject_hash:
                await repo.add_revocation(
                    scope_type="subject",
                    issuer=principal.issuer,
                    subject_hash=principal.subject_hash,
                    revoked_before=now,
                    reason=reason,
                )
        await repo.append_audit_event(
            event_type="desktop.session.revoked",
            issuer=principal.issuer or "internal",
            sub_hash=principal.sub_audit_hash or sha256_subject_audit_hash(principal.actor_id),
            email_verified=principal.email_verified,
            account_id=None,
            ip_hash=audit_ctx.ip_hash,
            device_hash=audit_ctx.device_hash,
            ua_hash=audit_ctx.ua_hash,
            decision="revoked",
            reason=reason,
        )
        return rec.id

    async def delete_account(
        self,
        session: AsyncSession,
        principal: AuthenticatedPrincipal,
        *,
        audit_ctx: AuditRequestContext,
    ) -> int:
        """Execute D-88.3 erasure order atomically inside the caller's transaction:

        1. Write permanent `account_deleted` tombstone (ignores_iat=true).
        2. Revoke all user/subject desktop tokens BEFORE deleting ExternalIdentity.
        3. Delete ExternalIdentity rows.
        4. Revoke tenant memberships & mark user disabled/deleted.
        5. Append privacy-safe audit event.
        """
        if not principal.user_id:
            raise IdentityAuthError(
                status=400,
                code="desktop-request-invalid",
                title="Invalid principal",
                detail="Account deletion requires an authenticated user identity.",
            )

        repo = IdentityRepository(session)
        tenant_repo = TenantRepository(session)
        user = await repo.get_user(principal.user_id)
        identities = await repo.list_external_identities_for_user(principal.user_id)

        issuer = principal.issuer or (identities[0].issuer if identities else "internal")
        subject_hash = principal.subject_hash or (
            identities[0].subject_hash
            if identities
            else hash_subject_lookup(self._hash_key, issuer, principal.user_id)
        )
        email_hash = user.email_hash if user is not None else None

        # Step 1: Write permanent immutable tombstone (if already exists, fail closed as revoked).
        existing_tombstone = await repo.find_tombstone(user_id=principal.user_id)
        if existing_tombstone is not None:
            raise _tombstone_revoked_error()

        revoked_count = max(1, len(identities))
        await repo.create_tombstone(
            user_id=principal.user_id,
            issuer=issuer,
            subject_hash=subject_hash,
            email_hash=email_hash,
            revoked_tokens_count=revoked_count,
        )

        # Step 2: Revoke all tokens BEFORE deleting ExternalIdentity.
        await repo.add_revocation(
            scope_type="user",
            user_id=principal.user_id,
            revoked_before=None,
            reason="account_deleted",
        )
        seen_subjects: set[tuple[str, str]] = set()
        for ext in identities:
            seen_subjects.add((ext.issuer, ext.subject_hash))
        if principal.issuer and principal.subject_hash:
            seen_subjects.add((principal.issuer, principal.subject_hash))
        for ext_issuer, ext_sub_hash in seen_subjects:
            await repo.add_revocation(
                scope_type="subject",
                issuer=ext_issuer,
                subject_hash=ext_sub_hash,
                revoked_before=None,
                reason="account_deleted",
            )
        if principal.jti:
            await repo.add_revocation(
                scope_type="jti",
                jti=principal.jti,
                user_id=principal.user_id,
                reason="account_deleted",
            )

        # Step 3: Delete ExternalIdentity rows.
        await repo.delete_external_identities_for_user(principal.user_id)

        # Step 4: Revoke memberships & mark user deleted/inactive.
        await tenant_repo.revoke_all_memberships_for_user(principal.user_id)
        await repo.mark_user_deleted(principal.user_id)

        # Step 5: Append privacy-safe immutable audit event.
        await repo.append_audit_event(
            event_type="desktop.identity.account_deleted",
            issuer=issuer,
            sub_hash=principal.sub_audit_hash or sha256_subject_audit_hash(principal.user_id),
            email_verified=principal.email_verified,
            account_id=None,
            ip_hash=audit_ctx.ip_hash,
            device_hash=audit_ctx.device_hash,
            ua_hash=audit_ctx.ua_hash,
            decision="revoked",
            reason="account_deleted",
        )
        return revoked_count

    async def authenticate_web_oidc_claims(
        self,
        session: AsyncSession,
        claims: VerifiedWebIdTokenClaims,
        *,
        audit_ctx: AuditRequestContext,
        rate_limiter: ProvisioningRateLimiter,
    ) -> tuple[str, UUID, bool]:
        """Resolve or auto-provision a web OIDC user and pick their default active tenant.

        Returns ``(user_id, default_tenant_id, did_write)``. Reuses the exact tombstone,
        D-69 rate-limit, verified-email linking, and personal-workspace provisioning rules.
        """
        bearer_equiv = VerifiedBearerClaims(
            issuer=claims.issuer,
            subject=claims.subject,
            audience=claims.audience,
            exp=claims.exp,
            nbf=None,
            iat=claims.iat,
            jti=claims.jti,
            client_id=None,
            scopes=frozenset(),
            email=claims.email,
            email_verified=claims.email_verified,
            phone_number_e164=claims.phone_number_e164,
            phone_number_verified=claims.phone_number_verified,
            billing_account_id=claims.billing_account_id,
            tenant_id=claims.tenant_id,
            alg="RS256",
            kid="web-oidc",
        )
        principal, did_write = await self.authenticate_bearer_claims(
            session,
            bearer_equiv,
            audit_ctx=audit_ctx,
            rate_limiter=rate_limiter,
        )
        assert principal.user_id is not None
        rows = await TenantRepository(session).list_active_memberships_with_tenants(
            principal.user_id
        )
        if not rows:
            raise IdentityAuthError(
                status=403,
                code="ACCOUNT_UNAVAILABLE",
                title="Account unavailable",
                detail="No active workspace membership is available for this user.",
            )
        default_tenant_id = rows[0][1].id
        return principal.user_id, default_tenant_id, did_write

    async def resolve_or_provision_launch_ticket_identity(
        self,
        session: AsyncSession,
        ticket: VerifiedLaunchTicket,
        *,
        audit_ctx: AuditRequestContext,
        rate_limiter: ProvisioningRateLimiter,
    ) -> tuple[str, UUID, bool]:
        """Resolve or provision identity for a verified D13 one-time launch ticket.

        Enforces coordinator Q5 tightenings:
        - Reuse existing tenant matching `acct_uuid` (never duplicate).
        - If user already belongs to the target tenant, preserve local `membership.role`
          (ticket may NEVER escalate role); record an audit event on role mismatch.
        - Reject cross-account reuse if an existing user has memberships elsewhere and no
          membership in the ticket's target tenant (`403 ACCOUNT_FORBIDDEN`).
        - Respect permanent `account_deletion_tombstones` and active user/tenant status.
        """
        # Unlinked subject -> namespace ticket issuer so external_identities.issuer satisfies
        # ck_external_identities_issuer_len (>= 8 chars) and never collides with OIDC issuers.
        namespaced_issuer = f"launch_ticket:{ticket.issuer}"
        repo = IdentityRepository(session)
        tenant_repo = TenantRepository(session)
        subject_hash = hash_subject_lookup(self._hash_key, namespaced_issuer, ticket.subject)
        sub_audit_hash = sha256_subject_audit_hash(ticket.subject)

        # 1. Permanent tombstone check.
        if (
            await repo.find_tombstone(issuer=namespaced_issuer, subject_hash=subject_hash)
            is not None
        ):
            raise _tombstone_revoked_error()

        target_tenant = await tenant_repo.get_tenant_by_billing_account(ticket.acct_uuid)
        ext = await repo.get_external_identity(namespaced_issuer, ticket.subject)

        if ext is not None:
            user = await repo.get_user(ext.user_id)
            if user is None or user.status == "deleted":
                raise _tombstone_revoked_error()
            if await repo.find_tombstone(user_id=user.id) is not None:
                raise _tombstone_revoked_error()
            if not user.is_active or user.status != "active":
                raise IdentityAuthError(
                    status=403,
                    code="desktop-account-disabled",
                    title="Account disabled",
                    detail="This account is disabled.",
                )

            if target_tenant is not None:
                if target_tenant.status != "active":
                    raise IdentityAuthError(
                        status=403,
                        code="ACCOUNT_UNAVAILABLE",
                        title="Account unavailable",
                        detail="The target workspace is unavailable.",
                    )
                membership = await tenant_repo.get_membership(target_tenant.id, user.id)
                if membership is None:
                    raise IdentityAuthError(
                        status=403,
                        code="ACCOUNT_FORBIDDEN",
                        title="Workspace access denied",
                        detail="This account cannot enter the requested workspace.",
                    )
                if membership.status != "active":
                    raise IdentityAuthError(
                        status=403,
                        code="ACCOUNT_FORBIDDEN",
                        title="Workspace access denied",
                        detail="Membership for this workspace is not active.",
                    )
                # NEVER escalate local membership role from ticket claim.
                if ticket.role != membership.role:
                    await repo.append_audit_event(
                        event_type="web.ticket.role_mismatch",
                        issuer=namespaced_issuer,
                        sub_hash=sub_audit_hash,
                        email_verified=False,
                        account_id=ticket.acct_uuid,
                        ip_hash=audit_ctx.ip_hash,
                        device_hash=audit_ctx.device_hash,
                        ua_hash=audit_ctx.ua_hash,
                        decision="linked",
                        reason="local_role_preserved",
                    )
                return user.id, target_tenant.id, False

            # Existing user trying to bind to a brand-new acct they do not belong to.
            existing_memberships = await tenant_repo.list_active_memberships_with_tenants(user.id)
            if existing_memberships:
                raise IdentityAuthError(
                    status=403,
                    code="ACCOUNT_FORBIDDEN",
                    title="Workspace access denied",
                    detail="This account is already bound to another workspace.",
                )
            raise IdentityAuthError(
                status=403,
                code="ACCOUNT_UNAVAILABLE",
                title="Account unavailable",
                detail="No active workspace is available for this account.",
            )

        # Unlinked subject: apply D-69 provisioning rate limit.
        rate_decision = await rate_limiter.check_and_consume(
            audit_ctx.ip_hash,
            audit_ctx.device_hash,
        )
        if not rate_decision.allowed:
            await repo.append_audit_event(
                event_type="web.ticket.rate_limited",
                issuer=namespaced_issuer,
                sub_hash=sub_audit_hash,
                email_verified=False,
                account_id=ticket.acct_uuid,
                ip_hash=audit_ctx.ip_hash,
                device_hash=audit_ctx.device_hash,
                ua_hash=audit_ctx.ua_hash,
                decision="rate_limited",
                reason=rate_decision.reason or "rate_limited",
            )
            raise IdentityAuthError(
                status=429,
                code="AUTH_RATE_LIMITED",
                title="Sign-in rate limited",
                detail="Too many sign-in attempts. Please try again later.",
                headers={"Retry-After": str(rate_decision.retry_after_seconds or 60)},
            )

        if target_tenant is not None and target_tenant.status != "active":
            raise IdentityAuthError(
                status=403,
                code="ACCOUNT_UNAVAILABLE",
                title="Account unavailable",
                detail="The target workspace is unavailable.",
            )

        new_user_id = f"usr-{uuid4()}"
        await repo.create_user(
            user_id=new_user_id,
            email_hash=None,
            phone_e164_hash=None,
        )
        if target_tenant is None:
            # Create tenant bound to ticket acct UUID (reused on subsequent tickets).
            target_tenant = await tenant_repo.create_tenant(
                tenant_id=uuid4(),
                kind="organization",
                name=ticket.acct_name or "Workspace",
                status="active",
                billing_account_id=ticket.acct_uuid,
            )
        await tenant_repo.add_membership(
            membership_id=uuid4(),
            tenant_id=target_tenant.id,
            user_id=new_user_id,
            role=ticket.role,
            status="active",
        )
        await repo.create_external_identity(
            issuer=namespaced_issuer,
            subject=ticket.subject,
            subject_hash=subject_hash,
            user_id=new_user_id,
        )
        await repo.append_audit_event(
            event_type="web.ticket.provisioned",
            issuer=namespaced_issuer,
            sub_hash=sub_audit_hash,
            email_verified=False,
            account_id=ticket.acct_uuid,
            ip_hash=audit_ctx.ip_hash,
            device_hash=audit_ctx.device_hash,
            ua_hash=audit_ctx.ua_hash,
            decision="provisioned",
            reason="d13_launch_ticket",
        )
        return new_user_id, target_tenant.id, True
