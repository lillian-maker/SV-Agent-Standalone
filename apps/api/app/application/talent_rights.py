"""Talent (avatar likeness & voice) licensing guard, audit trail, and CLI governance service (B9).

Rules (Q-L1, Q-L2, Q-T1, Corrections #3, #5, #6):
- Read-only platform catalog is exposed to tenants; NO tenant HTTP write or audit-read routes exist.
- All writes go through governance CLI / test fixtures and append to talent_license_audit_events.
- Only review_status='approved' AND rights_status='authorized' (unexpired, adult, matching subject,
  required target_region in allowed_regions and not in excluded_regions, matching shot_kind/locale)
  pass assert_authorized().
- Every blocked check commits EXACTLY 1 append-only audit row in an independent transaction so the
  row persists even when the caller transaction rolls back (zero ledger/outbox/attempt side effects).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.db.avatar_dubbing_models import (
    PlatformLicensedTalentAssetRecord,
    TalentLicenseAuditEventRecord,
    TenantLicensedTalentAssetRecord,
)
from app.adapters.db.tenant_guard import SYSTEM_QUERY_EXECUTION_OPTION, tenant_scope
from app.domain.video.avatar_rights import (
    CURRENT_AVATAR_RIGHTS_POLICY_VERSION,
    AiDisclosurePolicy,
    ConsentMethod,
    TalentAssetRecordView,
    TalentLicenseCode,
    TalentLicenseError,
    TalentOwnerScope,
    TalentReviewStatus,
    TalentSourceKind,
    TalentSubjectType,
    evaluate_talent_rights,
)
from app.domain.video.locales import normalize_locale_bcp47, validate_target_region
from app.domain.video.media_assets import effective_rights_status


def _to_view(
    rec: PlatformLicensedTalentAssetRecord | TenantLicensedTalentAssetRecord,
    *,
    owner_scope: TalentOwnerScope,
) -> TalentAssetRecordView:
    return TalentAssetRecordView(
        id=rec.id,
        owner_scope=owner_scope,
        tenant_id=getattr(rec, "tenant_id", None),
        asset_code=rec.asset_code,
        subject_type=rec.subject_type,  # type: ignore[arg-type]
        source_kind=rec.source_kind,  # type: ignore[arg-type]
        provider_catalog_ref=rec.provider_catalog_ref,
        display_label=rec.display_label,
        supported_locales=tuple(str(x) for x in (rec.supported_locales or ())),
        allowed_shot_kinds=tuple(str(x) for x in (rec.allowed_shot_kinds or ())),
        allowed_uses=tuple(str(x) for x in (rec.allowed_uses or ())),
        allowed_regions=tuple(str(x) for x in (rec.allowed_regions or ())),
        excluded_regions=tuple(str(x) for x in (rec.excluded_regions or ())),
        rights_status=rec.rights_status,
        rights_effective_from=rec.rights_effective_from,
        rights_expires_at=rec.rights_expires_at,
        consent_proof_ref=rec.consent_proof_ref,
        consent_policy_version=rec.consent_policy_version,
        consent_method=rec.consent_method,  # type: ignore[arg-type]
        consent_subject_matches_footage=bool(rec.consent_subject_matches_footage),
        review_status=rec.review_status,  # type: ignore[arg-type]
        actor_age_verified_adult=bool(rec.actor_age_verified_adult),
        ai_disclosure_required=bool(rec.ai_disclosure_required),
        created_by=rec.created_by,
        created_at=rec.created_at,
        updated_at=rec.updated_at,
    )


async def append_talent_audit_event(
    session: AsyncSession,
    *,
    tenant_id: UUID | None,
    owner_scope: TalentOwnerScope,
    asset_id: UUID | None,
    action: str,
    outcome: str,
    reason_code: str | None = None,
    actor_id: str,
    actor_channel: str,
    details: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> TalentLicenseAuditEventRecord:
    rec = TalentLicenseAuditEventRecord(
        id=uuid4(),
        tenant_id=tenant_id,
        owner_scope=owner_scope,
        asset_id=asset_id,
        action=action[:64],
        outcome=outcome[:32],
        reason_code=reason_code[:64] if reason_code else None,
        actor_id=actor_id[:128],
        actor_channel=actor_channel[:32],
        details=dict(details or {}),
        created_at=now or datetime.now(UTC),
    )
    session.add(rec)
    await session.flush()
    return rec


async def commit_talent_audit_event_independent(
    session_factory: async_sessionmaker[AsyncSession] | None,
    *,
    fallback_session: AsyncSession | None = None,
    tenant_id: UUID | None,
    owner_scope: TalentOwnerScope,
    asset_id: UUID | None,
    action: str,
    outcome: str,
    reason_code: str | None = None,
    actor_id: str,
    actor_channel: str,
    details: dict[str, Any] | None = None,
) -> None:
    """Persist a blocked/opt-out audit event even if the caller's transaction rolls back."""
    if session_factory is not None:
        async with session_factory() as audit_session, audit_session.begin():
            await append_talent_audit_event(
                audit_session,
                tenant_id=tenant_id,
                owner_scope=owner_scope,
                asset_id=asset_id,
                action=action,
                outcome=outcome,
                reason_code=reason_code,
                actor_id=actor_id,
                actor_channel=actor_channel,
                details=details,
            )
        return
    if fallback_session is not None:
        await append_talent_audit_event(
            fallback_session,
            tenant_id=tenant_id,
            owner_scope=owner_scope,
            asset_id=asset_id,
            action=action,
            outcome=outcome,
            reason_code=reason_code,
            actor_id=actor_id,
            actor_channel=actor_channel,
            details=details,
        )


class TalentRightsService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        tenant_id: UUID,
        audit_session_factory: async_sessionmaker[AsyncSession] | None = None,
    ) -> None:
        self._session = session
        self._tenant_id = tenant_id
        self._audit_factory = audit_session_factory

    async def get_asset(
        self,
        asset_id: UUID,
        *,
        owner_scope: TalentOwnerScope,
    ) -> TalentAssetRecordView | None:
        if owner_scope == "platform":
            rec = await self._session.scalar(
                select(PlatformLicensedTalentAssetRecord).where(
                    PlatformLicensedTalentAssetRecord.id == asset_id
                )
            )
            return _to_view(rec, owner_scope="platform") if rec is not None else None
        if owner_scope == "tenant":
            trec = await self._session.scalar(
                select(TenantLicensedTalentAssetRecord).where(
                    TenantLicensedTalentAssetRecord.id == asset_id,
                    TenantLicensedTalentAssetRecord.tenant_id == self._tenant_id,
                )
            )
            return _to_view(trec, owner_scope="tenant") if trec is not None else None
        return None

    async def list_authorized_platform_assets(
        self,
        *,
        subject_type: str | None = None,
        locale: str | None = None,
        region: str | None = None,
        shot_kind: str | None = None,
        now: datetime | None = None,
    ) -> list[TalentAssetRecordView]:
        current = now or datetime.now(UTC)
        stmt = select(PlatformLicensedTalentAssetRecord).where(
            PlatformLicensedTalentAssetRecord.review_status == "approved",
            PlatformLicensedTalentAssetRecord.rights_status == "authorized",
        )
        if subject_type:
            stmt = stmt.where(PlatformLicensedTalentAssetRecord.subject_type == subject_type)
        stmt = stmt.order_by(PlatformLicensedTalentAssetRecord.asset_code.asc())
        rows = (await self._session.scalars(stmt)).all()
        norm_locale = normalize_locale_bcp47(locale) if locale else None
        norm_region = validate_target_region(region, required=False) if region else None
        out: list[TalentAssetRecordView] = []
        for row in rows:
            view = _to_view(row, owner_scope="platform")
            if not view.actor_age_verified_adult:
                continue
            if current < (
                view.rights_effective_from.replace(tzinfo=UTC)
                if view.rights_effective_from.tzinfo is None
                else view.rights_effective_from
            ):
                continue
            eff = effective_rights_status(
                view.rights_status, view.rights_expires_at, now=current
            )
            if eff.value != "authorized":
                continue
            if (
                norm_locale
                and view.supported_locales
                and norm_locale not in {normalize_locale_bcp47(x) for x in view.supported_locales}
            ):
                continue
            if shot_kind and view.allowed_shot_kinds and shot_kind not in view.allowed_shot_kinds:
                continue
            if norm_region:
                excl = {x.upper() for x in view.excluded_regions}
                allow = {x.upper() for x in view.allowed_regions}
                if norm_region in excl or ("GLOBAL" not in allow and norm_region not in allow):
                    continue
            out.append(view)
        return out

    async def assert_authorized(
        self,
        *,
        asset_id: UUID | None,
        owner_scope: str | None,
        expected_subject_type: TalentSubjectType,
        target_region: str | None,
        locale: str,
        shot_kind: str,
        actor_id: str = "system",
        actor_channel: str = "studio",
        action: str = "rights_check",
        now: datetime | None = None,
    ) -> TalentAssetRecordView:
        scope: TalentOwnerScope = "tenant" if owner_scope == "tenant" else "platform"
        asset: TalentAssetRecordView | None = None
        if asset_id is not None:
            asset = await self.get_asset(asset_id, owner_scope=scope)
        try:
            if asset_id is None:
                raise TalentLicenseError(
                    TalentLicenseCode.NOT_FOUND.value,
                    422,
                    f"Licensed {expected_subject_type} asset_id is required.",
                )
            evaluate_talent_rights(
                asset,
                expected_subject_type=expected_subject_type,
                target_region=target_region,
                locale=locale,
                shot_kind=shot_kind,
                now=now,
            )
        except Exception as exc:
            err_code = getattr(exc, "code", TalentLicenseCode.NOT_AUTHORIZED.value)
            await commit_talent_audit_event_independent(
                self._audit_factory,
                fallback_session=self._session,
                tenant_id=self._tenant_id,
                owner_scope=scope,
                asset_id=asset_id,
                action=action,
                outcome="blocked",
                reason_code=str(err_code),
                actor_id=actor_id,
                actor_channel=actor_channel,
                details={
                    "expected_subject_type": expected_subject_type,
                    "target_region": target_region,
                    "locale": locale,
                    "shot_kind": shot_kind,
                },
            )
            if isinstance(exc, TalentLicenseError):
                raise
            http_st = 404 if err_code == TalentLicenseCode.NOT_FOUND.value else 422
            raise TalentLicenseError(str(err_code), http_st, str(exc)) from exc
        assert asset is not None
        return asset

    async def record_ai_disclosure_opt_out_audit(
        self,
        *,
        policy: AiDisclosurePolicy,
        project_id: UUID | None,
        actor_id: str,
        actor_channel: str,
    ) -> None:
        if not policy.user_opted_out_visible_badge:
            return
        await append_talent_audit_event(
            self._session,
            tenant_id=self._tenant_id,
            owner_scope="platform",
            asset_id=None,
            action="ai_disclosure_visible_badge_opt_out",
            outcome="acknowledged",
            reason_code=None,
            actor_id=actor_id,
            actor_channel=actor_channel,
            details={
                "project_id": str(project_id) if project_id else None,
                "target_region": policy.target_region,
                "locale": policy.locale,
                "policy_version": policy.policy_version,
                "acknowledge_disclosure_responsibility": True,
            },
        )


async def upsert_platform_talent_asset(
    session: AsyncSession,
    *,
    asset_id: UUID | None = None,
    asset_code: str,
    subject_type: TalentSubjectType,
    source_kind: TalentSourceKind,
    provider_catalog_ref: str,
    display_label: str,
    supported_locales: Sequence[str],
    allowed_shot_kinds: Sequence[str],
    allowed_regions: Sequence[str],
    excluded_regions: Sequence[str] = (),
    rights_status: str = "unverified",
    rights_effective_from: datetime | None = None,
    rights_expires_at: datetime | None = None,
    consent_proof_ref: str | None = None,
    consent_policy_version: str = CURRENT_AVATAR_RIGHTS_POLICY_VERSION,
    consent_method: ConsentMethod = "vendor_hosted_consent",
    consent_subject_matches_footage: bool = False,
    review_status: TalentReviewStatus = "pending",
    actor_age_verified_adult: bool = False,
    ai_disclosure_required: bool = True,
    actor_id: str,
    actor_channel: str = "ops_cli",
) -> TalentAssetRecordView:
    now = datetime.now(UTC)
    existing = await session.scalar(
        select(PlatformLicensedTalentAssetRecord).where(
            PlatformLicensedTalentAssetRecord.asset_code == asset_code
        )
    )
    if existing is None:
        rec = PlatformLicensedTalentAssetRecord(
            id=asset_id or uuid4(),
            asset_code=asset_code,
            subject_type=subject_type,
            source_kind=source_kind,
            provider_catalog_ref=provider_catalog_ref,
            display_label=display_label,
            supported_locales=[normalize_locale_bcp47(x) for x in supported_locales],
            allowed_shot_kinds=list(allowed_shot_kinds),
            allowed_uses=["commercial_ad", "ecommerce_product"],
            allowed_regions=[str(validate_target_region(x, required=True)) for x in allowed_regions],
            excluded_regions=[str(validate_target_region(x, required=True)) for x in excluded_regions],
            rights_status=rights_status,
            rights_effective_from=rights_effective_from or now,
            rights_expires_at=rights_expires_at,
            consent_proof_ref=consent_proof_ref,
            consent_policy_version=consent_policy_version,
            consent_method=consent_method,
            consent_subject_matches_footage=consent_subject_matches_footage,
            review_status=review_status,
            actor_age_verified_adult=actor_age_verified_adult,
            ai_disclosure_required=ai_disclosure_required,
            created_by=actor_id,
            created_at=now,
            updated_at=now,
        )
        session.add(rec)
        action = "platform_talent_created"
    else:
        existing.display_label = display_label
        existing.provider_catalog_ref = provider_catalog_ref
        existing.supported_locales = [normalize_locale_bcp47(x) for x in supported_locales]
        existing.allowed_shot_kinds = list(allowed_shot_kinds)
        existing.allowed_regions = [str(validate_target_region(x, required=True)) for x in allowed_regions]
        existing.excluded_regions = [str(validate_target_region(x, required=True)) for x in excluded_regions]
        existing.rights_status = rights_status
        existing.rights_expires_at = rights_expires_at
        existing.consent_proof_ref = consent_proof_ref
        existing.consent_policy_version = consent_policy_version
        existing.consent_method = consent_method
        existing.consent_subject_matches_footage = consent_subject_matches_footage
        existing.review_status = review_status
        existing.actor_age_verified_adult = actor_age_verified_adult
        existing.ai_disclosure_required = ai_disclosure_required
        existing.updated_at = now
        rec = existing
        action = "platform_talent_updated"
    await session.flush()
    await append_talent_audit_event(
        session,
        tenant_id=None,
        owner_scope="platform",
        asset_id=rec.id,
        action=action,
        outcome="applied",
        actor_id=actor_id,
        actor_channel=actor_channel,
        details={
            "asset_code": rec.asset_code,
            "subject_type": rec.subject_type,
            "rights_status": rec.rights_status,
            "review_status": rec.review_status,
            "consent_method": rec.consent_method,
        },
        now=now,
    )
    return _to_view(rec, owner_scope="platform")


async def upsert_tenant_talent_asset(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    asset_id: UUID | None = None,
    asset_code: str,
    subject_type: TalentSubjectType,
    source_kind: TalentSourceKind = "tenant_verified_upload",
    provider_catalog_ref: str,
    display_label: str,
    supported_locales: Sequence[str],
    allowed_shot_kinds: Sequence[str],
    allowed_regions: Sequence[str],
    excluded_regions: Sequence[str] = (),
    rights_status: str = "unverified",
    rights_effective_from: datetime | None = None,
    rights_expires_at: datetime | None = None,
    consent_proof_ref: str | None = None,
    consent_policy_version: str = CURRENT_AVATAR_RIGHTS_POLICY_VERSION,
    consent_method: ConsentMethod = "subject_live_recording",
    consent_subject_matches_footage: bool = False,
    review_status: TalentReviewStatus = "pending",
    actor_age_verified_adult: bool = False,
    ai_disclosure_required: bool = True,
    actor_id: str,
    actor_channel: str = "ops_cli",
) -> TalentAssetRecordView:
    now = datetime.now(UTC)
    existing = await session.scalar(
        select(TenantLicensedTalentAssetRecord).where(
            TenantLicensedTalentAssetRecord.tenant_id == tenant_id,
            TenantLicensedTalentAssetRecord.asset_code == asset_code,
        )
    )
    if existing is None:
        rec = TenantLicensedTalentAssetRecord(
            id=asset_id or uuid4(),
            tenant_id=tenant_id,
            asset_code=asset_code,
            subject_type=subject_type,
            source_kind=source_kind,
            provider_catalog_ref=provider_catalog_ref,
            display_label=display_label,
            supported_locales=[normalize_locale_bcp47(x) for x in supported_locales],
            allowed_shot_kinds=list(allowed_shot_kinds),
            allowed_uses=["commercial_ad", "ecommerce_product"],
            allowed_regions=[str(validate_target_region(x, required=True)) for x in allowed_regions],
            excluded_regions=[str(validate_target_region(x, required=True)) for x in excluded_regions],
            rights_status=rights_status,
            rights_effective_from=rights_effective_from or now,
            rights_expires_at=rights_expires_at,
            consent_proof_ref=consent_proof_ref,
            consent_policy_version=consent_policy_version,
            consent_method=consent_method,
            consent_subject_matches_footage=consent_subject_matches_footage,
            review_status=review_status,
            actor_age_verified_adult=actor_age_verified_adult,
            ai_disclosure_required=ai_disclosure_required,
            created_by=actor_id,
            created_at=now,
            updated_at=now,
        )
        session.add(rec)
        action = "tenant_talent_created"
    else:
        existing.display_label = display_label
        existing.provider_catalog_ref = provider_catalog_ref
        existing.supported_locales = [normalize_locale_bcp47(x) for x in supported_locales]
        existing.allowed_shot_kinds = list(allowed_shot_kinds)
        existing.allowed_regions = [str(validate_target_region(x, required=True)) for x in allowed_regions]
        existing.excluded_regions = [str(validate_target_region(x, required=True)) for x in excluded_regions]
        existing.rights_status = rights_status
        existing.rights_expires_at = rights_expires_at
        existing.consent_proof_ref = consent_proof_ref
        existing.consent_policy_version = consent_policy_version
        existing.consent_method = consent_method
        existing.consent_subject_matches_footage = consent_subject_matches_footage
        existing.review_status = review_status
        existing.actor_age_verified_adult = actor_age_verified_adult
        existing.ai_disclosure_required = ai_disclosure_required
        existing.updated_at = now
        rec = existing
        action = "tenant_talent_updated"
    await session.flush()
    await append_talent_audit_event(
        session,
        tenant_id=tenant_id,
        owner_scope="tenant",
        asset_id=rec.id,
        action=action,
        outcome="applied",
        actor_id=actor_id,
        actor_channel=actor_channel,
        details={
            "asset_code": rec.asset_code,
            "subject_type": rec.subject_type,
            "rights_status": rec.rights_status,
            "review_status": rec.review_status,
            "consent_method": rec.consent_method,
        },
        now=now,
    )
    return _to_view(rec, owner_scope="tenant")


async def review_or_revoke_talent_asset(
    session: AsyncSession,
    *,
    owner_scope: TalentOwnerScope,
    asset_id: UUID,
    tenant_id: UUID | None = None,
    review_status: TalentReviewStatus | None = None,
    rights_status: str | None = None,
    actor_id: str,
    actor_channel: str = "ops_cli",
    reason: str = "",
) -> TalentAssetRecordView:
    now = datetime.now(UTC)
    if owner_scope == "platform":
        rec: PlatformLicensedTalentAssetRecord | TenantLicensedTalentAssetRecord | None = (
            await session.scalar(
                select(PlatformLicensedTalentAssetRecord).where(
                    PlatformLicensedTalentAssetRecord.id == asset_id
                )
            )
        )
    else:
        if tenant_id is None:
            raise TalentLicenseError(
                TalentLicenseCode.NOT_FOUND.value, 404, "tenant_id is required for tenant scope."
            )
        rec = await session.scalar(
            select(TenantLicensedTalentAssetRecord).where(
                TenantLicensedTalentAssetRecord.id == asset_id,
                TenantLicensedTalentAssetRecord.tenant_id == tenant_id,
            )
        )
    if rec is None:
        raise TalentLicenseError(TalentLicenseCode.NOT_FOUND.value, 404, "Talent asset not found.")
    if review_status is not None:
        rec.review_status = review_status
    if rights_status is not None:
        rec.rights_status = rights_status
    rec.updated_at = now
    await session.flush()
    action = "talent_revoked" if rights_status == "revoked" else "talent_reviewed"
    await append_talent_audit_event(
        session,
        tenant_id=tenant_id if owner_scope == "tenant" else None,
        owner_scope=owner_scope,
        asset_id=rec.id,
        action=action,
        outcome="applied",
        actor_id=actor_id,
        actor_channel=actor_channel,
        details={
            "review_status": rec.review_status,
            "rights_status": rec.rights_status,
            "reason": reason[:300],
        },
        now=now,
    )
    return _to_view(rec, owner_scope=owner_scope)


async def reconcile_expiring_talent_assets(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    now: datetime | None = None,
) -> int:
    """Cross-tenant scan that marks expired authorized talent assets and writes audit rows.

    Always executes cross-tenant scan with SYSTEM_QUERY_EXECUTION_OPTION and wraps per-tenant
    writes in tenant_scope(tid) (matches B8 R3-1 reconciler safety rules).
    """
    current = now or datetime.now(UTC)
    expired_count = 0

    # 1. Global platform table.
    async with session_factory() as s_plat, s_plat.begin():
        plat_rows = (
            await s_plat.scalars(
                select(PlatformLicensedTalentAssetRecord).where(
                    PlatformLicensedTalentAssetRecord.rights_status == "authorized",
                    PlatformLicensedTalentAssetRecord.rights_expires_at.is_not(None),
                    PlatformLicensedTalentAssetRecord.rights_expires_at <= current,
                )
            )
        ).all()
        for row in plat_rows:
            row.rights_status = "expired"
            row.updated_at = current
            await append_talent_audit_event(
                s_plat,
                tenant_id=None,
                owner_scope="platform",
                asset_id=row.id,
                action="talent_auto_expired",
                outcome="applied",
                reason_code=TalentLicenseCode.EXPIRED.value,
                actor_id="reconciler",
                actor_channel="system",
                details={"asset_code": row.asset_code},
                now=current,
            )
            expired_count += 1

    # 2. Cross-tenant discovery using SYSTEM_QUERY_EXECUTION_OPTION.
    async with session_factory() as s_scan:
        tenant_ids = list(
            (
                await s_scan.scalars(
                    select(TenantLicensedTalentAssetRecord.tenant_id)
                    .distinct()
                    .where(
                        TenantLicensedTalentAssetRecord.rights_status == "authorized",
                        TenantLicensedTalentAssetRecord.rights_expires_at.is_not(None),
                        TenantLicensedTalentAssetRecord.rights_expires_at <= current,
                    )
                    .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
                )
            ).all()
        )

    for tid in tenant_ids:
        with tenant_scope(tid):
            async with session_factory() as s_t, s_t.begin():
                t_rows = (
                    await s_t.scalars(
                        select(TenantLicensedTalentAssetRecord).where(
                            TenantLicensedTalentAssetRecord.tenant_id == tid,
                            TenantLicensedTalentAssetRecord.rights_status == "authorized",
                            TenantLicensedTalentAssetRecord.rights_expires_at.is_not(None),
                            TenantLicensedTalentAssetRecord.rights_expires_at <= current,
                        )
                    )
                ).all()
                for t_row in t_rows:
                    t_row.rights_status = "expired"
                    t_row.updated_at = current
                    await append_talent_audit_event(
                        s_t,
                        tenant_id=tid,
                        owner_scope="tenant",
                        asset_id=t_row.id,
                        action="talent_auto_expired",
                        outcome="applied",
                        reason_code=TalentLicenseCode.EXPIRED.value,
                        actor_id="reconciler",
                        actor_channel="system",
                        details={"asset_code": t_row.asset_code},
                        now=current,
                    )
                    expired_count += 1

    return expired_count
