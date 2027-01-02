"""Domain rules for avatar/voice licensing, consent metadata, and AI disclosure policy (B9 / AD-12)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID

from app.domain.video.locales import normalize_locale_bcp47, validate_target_region
from app.domain.video.media_assets import MediaAssetRightsStatus, effective_rights_status

CURRENT_AVATAR_RIGHTS_POLICY_VERSION = "avatar-rights-v1"

AVATAR_RIGHTS_POLICY_VERSIONS: dict[str, dict[str, str]] = {
    "avatar-rights-v1": {
        "status": "pending_owner_approval",
        "scope": "licensed_avatar_and_voice_generation",
        "text_zh": (
            "【草稿·待法务审定】我确认所选数字人形象与声音仅用于授权范围与有效地区内的商品展示与商业营销，"
            "不用于冒充真实消费者证言、违法误导或未授权第三方宣传，并按目标市场要求进行合成内容标识。"
        ),
    }
}

AI_BADGE_PLACEHOLDER_BY_LOCALE: dict[str, str] = {
    "zh-CN": "AI 生成",
    "en-US": "AI-generated",
}

TalentOwnerScope = Literal["platform", "tenant"]
TalentSubjectType = Literal["avatar_likeness", "voice"]
TalentSourceKind = Literal[
    "platform_stock_licensed",
    "vendor_consented_actor",
    "tenant_verified_upload",
]
ConsentMethod = Literal[
    "subject_live_recording",
    "vendor_hosted_consent",
    "written_and_oral",
]
TalentReviewStatus = Literal["pending", "approved", "rejected"]

VALID_CONSENT_METHODS: frozenset[str] = frozenset(
    {"subject_live_recording", "vendor_hosted_consent", "written_and_oral"}
)
VALID_REVIEW_STATUSES: frozenset[str] = frozenset({"pending", "approved", "rejected"})
VALID_SUBJECT_TYPES: frozenset[str] = frozenset({"avatar_likeness", "voice"})
VALID_SOURCE_KINDS: frozenset[str] = frozenset(
    {"platform_stock_licensed", "vendor_consented_actor", "tenant_verified_upload"}
)
VALID_OWNER_SCOPES: frozenset[str] = frozenset({"platform", "tenant"})


class TalentLicenseError(Exception):
    def __init__(self, code: str, http_status: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.http_status = http_status


class AiDisclosureError(Exception):
    def __init__(self, code: str, http_status: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.http_status = http_status


class TalentLicenseCode(StrEnum):
    NOT_FOUND = "TALENT_LICENSE_NOT_FOUND"
    NOT_AUTHORIZED = "TALENT_LICENSE_NOT_AUTHORIZED"
    EXPIRED = "TALENT_LICENSE_EXPIRED"
    REGION_REQUIRED = "TALENT_LICENSE_REGION_REQUIRED"
    REGION_INVALID = "TALENT_LICENSE_REGION_INVALID"
    REGION_RESTRICTED = "TALENT_LICENSE_REGION_RESTRICTED"
    SUBJECT_MISMATCH = "TALENT_LICENSE_SUBJECT_MISMATCH"
    SCOPE_MISMATCH = "TALENT_LICENSE_SCOPE_MISMATCH"


@dataclass(frozen=True, slots=True)
class TalentAssetRecordView:
    id: UUID
    owner_scope: TalentOwnerScope
    tenant_id: UUID | None
    asset_code: str
    subject_type: TalentSubjectType
    source_kind: TalentSourceKind
    provider_catalog_ref: str
    display_label: str
    supported_locales: tuple[str, ...]
    allowed_shot_kinds: tuple[str, ...]
    allowed_uses: tuple[str, ...]
    allowed_regions: tuple[str, ...]
    excluded_regions: tuple[str, ...]
    rights_status: str
    rights_effective_from: datetime
    rights_expires_at: datetime | None
    consent_proof_ref: str | None
    consent_policy_version: str
    consent_method: ConsentMethod
    consent_subject_matches_footage: bool
    review_status: TalentReviewStatus
    actor_age_verified_adult: bool
    ai_disclosure_required: bool
    created_by: str
    created_at: datetime
    updated_at: datetime

    def to_seller_public_dict(self, *, now: datetime | None = None) -> dict[str, Any]:
        """Seller-safe projection: NEVER exposes internal provider_catalog_ref or consent_proof_ref."""
        eff = effective_rights_status(self.rights_status, self.rights_expires_at, now=now)
        return {
            "id": str(self.id),
            "owner_scope": self.owner_scope,
            "asset_code": self.asset_code,
            "subject_type": self.subject_type,
            "display_label": self.display_label,
            "supported_locales": list(self.supported_locales),
            "allowed_shot_kinds": list(self.allowed_shot_kinds),
            "allowed_regions": list(self.allowed_regions),
            "rights_status": eff.value,
            "review_status": self.review_status,
            "rights_expires_at": (
                self.rights_expires_at.astimezone(UTC).isoformat().replace("+00:00", "Z")
                if self.rights_expires_at is not None
                else None
            ),
            "ai_disclosure_required": self.ai_disclosure_required,
            "consent_policy_version": self.consent_policy_version,
        }


def _aware(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def evaluate_talent_rights(
    asset: TalentAssetRecordView | None,
    *,
    expected_subject_type: TalentSubjectType,
    target_region: str | None,
    locale: str,
    shot_kind: str,
    now: datetime | None = None,
) -> None:
    """Pure fail-closed rights verification called before quoting, reserving, or provider calls.

    Order:
    1. Existence & subject type
    2. Target region presence & format (ISO-3166-1 alpha-2 or GLOBAL)
    3. Compliance review_status == 'approved'
    4. Adult verification
    5. Effective rights_status == 'authorized' and within [effective_from, expires_at)
    6. Region allow/exclude rules (excluded takes precedence)
    7. Shot kind & locale scope
    """
    current = _aware(now or datetime.now(UTC))
    if asset is None:
        raise TalentLicenseError(
            TalentLicenseCode.NOT_FOUND.value,
            404,
            "Licensed avatar or voice asset not found.",
        )
    if asset.subject_type != expected_subject_type:
        raise TalentLicenseError(
            TalentLicenseCode.SUBJECT_MISMATCH.value,
            422,
            f"Asset {asset.asset_code} has subject_type={asset.subject_type}, "
            f"expected {expected_subject_type}.",
        )
    region = validate_target_region(target_region, required=True)
    assert region is not None

    if asset.review_status != "approved":
        raise TalentLicenseError(
            TalentLicenseCode.NOT_AUTHORIZED.value,
            422,
            f"Asset {asset.asset_code} is not approved (review_status={asset.review_status}).",
        )
    if not asset.actor_age_verified_adult:
        raise TalentLicenseError(
            TalentLicenseCode.NOT_AUTHORIZED.value,
            422,
            f"Asset {asset.asset_code} has not been verified as an adult subject.",
        )
    if current < _aware(asset.rights_effective_from):
        raise TalentLicenseError(
            TalentLicenseCode.EXPIRED.value,
            422,
            f"Asset {asset.asset_code} authorization is not effective yet.",
        )
    eff_status = effective_rights_status(
        asset.rights_status,
        asset.rights_expires_at,
        now=current,
    )
    if eff_status is MediaAssetRightsStatus.EXPIRED:
        raise TalentLicenseError(
            TalentLicenseCode.EXPIRED.value,
            422,
            f"Asset {asset.asset_code} authorization has expired.",
        )
    if eff_status is not MediaAssetRightsStatus.AUTHORIZED:
        raise TalentLicenseError(
            TalentLicenseCode.NOT_AUTHORIZED.value,
            422,
            f"Asset {asset.asset_code} rights_status={eff_status.value} is not authorized.",
        )

    excluded = {r.strip().upper() for r in asset.excluded_regions if r.strip()}
    allowed = {r.strip().upper() for r in asset.allowed_regions if r.strip()}
    if region in excluded:
        raise TalentLicenseError(
            TalentLicenseCode.REGION_RESTRICTED.value,
            422,
            f"Asset {asset.asset_code} is excluded in target_region={region}.",
        )
    if "GLOBAL" not in allowed and region not in allowed:
        raise TalentLicenseError(
            TalentLicenseCode.REGION_RESTRICTED.value,
            422,
            f"Asset {asset.asset_code} is not licensed for target_region={region}.",
        )

    norm_locale = normalize_locale_bcp47(locale)
    supported_locales = {normalize_locale_bcp47(loc) for loc in asset.supported_locales}
    if supported_locales and norm_locale not in supported_locales:
        raise TalentLicenseError(
            TalentLicenseCode.SCOPE_MISMATCH.value,
            422,
            f"Asset {asset.asset_code} does not support locale={norm_locale}.",
        )
    allowed_kinds = {k.strip() for k in asset.allowed_shot_kinds if k.strip()}
    if allowed_kinds and shot_kind not in allowed_kinds:
        raise TalentLicenseError(
            TalentLicenseCode.SCOPE_MISMATCH.value,
            422,
            f"Asset {asset.asset_code} is not licensed for shot_kind={shot_kind}.",
        )


@dataclass(frozen=True, slots=True)
class AiDisclosurePolicy:
    """Owner-approved Q-L2 AI disclosure rule (NO global off switch config)."""

    implicit_metadata_applied: bool
    visible_badge_applied: bool
    badge_text: str | None
    target_region: str
    locale: str
    policy_version: str
    user_opted_out_visible_badge: bool
    acknowledge_disclosure_responsibility: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "required": True,
            "implicit_metadata_applied": self.implicit_metadata_applied,
            "visible_badge_applied": self.visible_badge_applied,
            "badge_text": self.badge_text,
            "target_region": self.target_region,
            "locale": self.locale,
            "policy_version": self.policy_version,
            "user_opted_out_visible_badge": self.user_opted_out_visible_badge,
        }

    def to_mp4_metadata(self) -> dict[str, str]:
        return {
            "comment": (
                f"ai_generated=true;disclosure_policy={self.policy_version};"
                f"target_region={self.target_region};locale={self.locale};"
                f"visible_badge={str(self.visible_badge_applied).lower()}"
            ),
            "ai_generated": "true",
        }


def resolve_ai_disclosure_policy(
    *,
    target_region: str,
    locale: str,
    visible_badge: bool | None = None,
    acknowledge_disclosure_responsibility: bool = False,
) -> AiDisclosurePolicy:
    """Resolve Q-L2 AI disclosure policy deterministically in the domain layer.

    - Implicit metadata & envelope ai_disclosure are ALWAYS mandatory (cannot be disabled).
    - target_region == 'CN': visible badge is mandatory and cannot be turned off.
    - Other regions: visible badge defaults ON; opting out requires explicit
      acknowledge_disclosure_responsibility=True.
    """
    region = validate_target_region(target_region, required=True)
    assert region is not None
    norm_locale = normalize_locale_bcp47(locale)
    badge_text = AI_BADGE_PLACEHOLDER_BY_LOCALE.get(norm_locale, "AI-generated")

    requested_visible = True if visible_badge is None else bool(visible_badge)
    opted_out = False
    if not requested_visible:
        if region == "CN":
            raise AiDisclosureError(
                "AI_DISCLOSURE_BADGE_REQUIRED_FOR_REGION",
                422,
                "Visible AI-generated badge is mandatory and cannot be disabled for target_region=CN.",
            )
        if acknowledge_disclosure_responsibility is not True:
            raise AiDisclosureError(
                "AI_DISCLOSURE_ACK_REQUIRED",
                422,
                "Turning off the visible AI badge outside CN requires explicit "
                "acknowledge_disclosure_responsibility=true.",
            )
        opted_out = True

    return AiDisclosurePolicy(
        implicit_metadata_applied=True,
        visible_badge_applied=requested_visible,
        badge_text=badge_text if requested_visible else None,
        target_region=region,
        locale=norm_locale,
        policy_version=CURRENT_AVATAR_RIGHTS_POLICY_VERSION,
        user_opted_out_visible_badge=opted_out,
        acknowledge_disclosure_responsibility=bool(acknowledge_disclosure_responsibility),
    )


def build_implicit_ai_disclosure_metadata(
    *,
    locale: str,
    target_region: str | None = None,
    policy_version: str = CURRENT_AVATAR_RIGHTS_POLICY_VERSION,
) -> dict[str, str]:
    """Build mandatory implicit MP4 metadata tags for AI-generated videos (W6-I3 / §3.5.2)."""
    norm_locale = normalize_locale_bcp47(locale)
    region_part = (target_region or "").strip().upper() or "GLOBAL"
    return {
        "comment": (
            f"ai_generated=true;disclosure_policy={policy_version};"
            f"target_region={region_part};locale={norm_locale}"
        ),
        "ai_generated": "true",
    }


def shot_requires_licensed_voice(
    *,
    shot_kind: str,
    lip_sync_enabled: bool = False,
    locale: str | None = None,
    source_locale: str | None = None,
    voice_asset_id: UUID | str | None = None,
    derivation_kind: str | None = None,
    brief: dict[str, Any] | None = None,
) -> bool:
    """Return True when a shot MUST use an authorized voice_asset_id (no default voice fallback).

    Per W6-Q1 v1.2 §3.5.2, native non-zh-CN narration (e.g. original ``en-US`` project) is
    allowed WITHOUT a B9 licensed voice asset ONLY when ALL 4 conditions hold simultaneously:
    1. ``shot_kind == 'standard_gen'``
    2. ``lip_sync_enabled is False``
    3. Not a ``multilingual_dub`` derivation (arg or ``brief['derivation_kind']``)
    4. Shot locale equals project ``source_locale`` AND no custom/licensed ``voice_asset_id`` is bound.

    Foreign dubbing, cloned/licensed voices, digital humans, and lip-sync shots ALWAYS stay on B9.
    """
    if (shot_kind or "standard_gen") != "standard_gen":
        return True
    if bool(lip_sync_enabled):
        return True
    if derivation_kind == "multilingual_dub":
        return True
    if isinstance(brief, dict) and brief.get("derivation_kind") == "multilingual_dub":
        return True
    if voice_asset_id is not None and str(voice_asset_id).strip():
        return True

    eff_locale = normalize_locale_bcp47(str(locale or "zh-CN").strip() or "zh-CN")
    raw_source: object = source_locale
    if (raw_source is None or not str(raw_source).strip()) and isinstance(brief, dict):
        raw_source = brief.get("source_locale") or brief.get("language")
    eff_source_locale = normalize_locale_bcp47(str(raw_source or "zh-CN").strip() or "zh-CN")
    return eff_locale != eff_source_locale


def project_ai_disclosure_trigger_shots(project: Any, shots: Any) -> list[Any]:
    """Return shots that trigger mandatory AI disclosure (avatar, lip-sync, or foreign dubbing)."""
    brief = project.brief if isinstance(getattr(project, "brief", None), dict) else {}
    raw_src = str(brief.get("source_locale") or brief.get("language") or "zh-CN")
    source_locale = normalize_locale_bcp47(raw_src)
    triggers: list[Any] = []
    for shot in shots:
        shot_kind = getattr(shot, "shot_kind", None)
        kind_val = (
            str(shot_kind.value)
            if shot_kind is not None and hasattr(shot_kind, "value")
            else str(shot_kind or "standard_gen")
        )
        lip_sync = bool(getattr(shot, "lip_sync_enabled", False))
        shot_locale = normalize_locale_bcp47(str(getattr(shot, "locale", None) or source_locale))
        if kind_val != "standard_gen" or lip_sync or shot_locale != source_locale:
            triggers.append(shot)
    return triggers


def resolve_project_ai_disclosure_target_region(trigger_shots: Any) -> str:
    """Resolve strictest target_region from triggering shots (CN wins; missing raises)."""
    ordered = sorted(trigger_shots, key=lambda s: getattr(s, "position", 0))
    regions: list[str] = []
    for shot in ordered:
        raw = getattr(shot, "target_region", None)
        if isinstance(raw, str) and raw.strip():
            validated = validate_target_region(raw.strip(), required=True)
            assert validated is not None
            regions.append(validated)
    if not regions:
        validate_target_region(None, required=True)
    if "CN" in regions:
        return "CN"
    return regions[0]


def resolve_project_ai_disclosure_policy(
    *,
    project: Any,
    shots: Any,
    visible_badge: bool | None = None,
    acknowledge_disclosure_responsibility: bool | None = None,
) -> AiDisclosurePolicy | None:
    """Resolve project-level AI disclosure policy for projects with synthetic/dubbing shots.

    Returns None for pure standard_gen projects so baseline assembly stays byte-for-byte unchanged.
    """
    triggers = project_ai_disclosure_trigger_shots(project, shots)
    if not triggers:
        return None
    brief = project.brief if isinstance(getattr(project, "brief", None), dict) else {}
    region = resolve_project_ai_disclosure_target_region(triggers)
    raw_locale = str(brief.get("language") or getattr(triggers[0], "locale", None) or "zh-CN")
    locale = normalize_locale_bcp47(raw_locale)
    existing = brief.get("ai_disclosure") if isinstance(brief.get("ai_disclosure"), dict) else None
    if visible_badge is None:
        if (
            region != "CN"
            and existing is not None
            and existing.get("user_opted_out_visible_badge") is True
            and existing.get("visible_badge_applied") is False
        ):
            eff_visible: bool | None = False
            eff_ack = True if acknowledge_disclosure_responsibility is None else bool(acknowledge_disclosure_responsibility)
        else:
            eff_visible = None
            eff_ack = False if acknowledge_disclosure_responsibility is None else bool(acknowledge_disclosure_responsibility)
    else:
        eff_visible = bool(visible_badge)
        eff_ack = False if acknowledge_disclosure_responsibility is None else bool(acknowledge_disclosure_responsibility)
    return resolve_ai_disclosure_policy(
        target_region=region,
        locale=locale,
        visible_badge=eff_visible,
        acknowledge_disclosure_responsibility=eff_ack,
    )
