"""Pure product identity injection, image hygiene gate, and visual appearance lock helpers (W5-FIX8 / W6-I2)."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlparse
from uuid import UUID

from app.domain.products.entities import FactStatus, ProductFact, ProductSnapshot
from app.domain.scripts.validation import (
    normalize_claim,
    validate_excluded_text,
    validate_prohibited_text,
)
from app.domain.video.asset_hygiene import (
    IMAGE_CLAIM_ATTESTATION_REQUIRED,
    IMAGE_CONTAINS_UNCONFIRMED_CLAIM,
    AssetHygieneGrade,
    ImageHygieneError,
    ProductImageClaimChecker,
    ProductImageHygieneRecord,
    decode_image_data_uri,
    enforce_product_image_hygiene,
)

_ELIGIBLE_FACT_STATUSES = frozenset({FactStatus.CONFIRMED, FactStatus.LOCKED})
_VISUAL_CLAIM_TYPE_PRIORITY: tuple[str, ...] = (
    "appearance",
    "material",
    "design",
    "color",
    "structure",
    "dimension",
    "weight",
    "spec",
    "feature",
)
_MAX_CONFIRMED_SPECS = 4
_MAX_APPEARANCE_NOTES_CHARS = 180

# Strip numeric measurements, claims, awards, certifications, rankings, and efficacy terms
# from visual appearance locks so video models do not hallucinate garbled text or badges.
_NON_VISUAL_PHRASE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(?:(?:仅|净|毛)?重|重量(?:约|仅|为)?)\s*\d[\d,]*(?:\.\d+)?\s*(?:毫克|千克|公斤|克|斤|mg|kg|g|oz|lbs?)",
        re.IGNORECASE,
    ),
    re.compile(r"\b\d[\d,]*(?:\.\d+)?\s*(?:%|pa|kpa|mpa|oz|ml|l|g|kg|w|v|mah|db|dbm|°f|°c|mins?|minutes?|hrs?|hours?|days?|x|倍|小时|分钟|秒|克|毫克|毫升|升|瓦|万|元)\b\+?", re.IGNORECASE),
    re.compile(r"\b\d[\d,]*(?:\.\d+)?\s*\+\s*(?:families|users|customers|reviews|modes|jets|bottles|parts|levels)?\b", re.IGNORECASE),
    re.compile(r"\b(?:global\s+|sales\s+)?no\.?\s*1\b", re.IGNORECASE),
    re.compile(r"#\s*1\b"),
    re.compile(r"\b(?:fda\s+approved|fda|hsa/?fsa|bpa[- ]?free|clinically\s+proven|certified|patented|award(?:s|-winning)?|winner|nappa|mom'?s\s+choice|mumsnet|buzzfeed|creative\s+child|mother\s*&\s*baby)\b", re.IGNORECASE),
    re.compile(r"\b(?:rapid\s+wash|steam\s+sterilization|steriliz\w*|antibacterial|kills?\s+germs?|hygienic\s+storage|boosting\s+[\w\s]+efficiency|efficiency\s+boost|pumping\s+efficiency|water\s+pressure|multi-angle\s+jets?|auto\s+stop|suction\s+levels?|based\s+on\s+internal\s+user\s+feedback|less\s+water\s+than\s+hand\s+washing|internal\s+user\s+feedback)\b", re.IGNORECASE),
    re.compile(r"(?:\d[\d,]*(?:\.\d+)?\s*(?:小时|分钟|秒|克|千克|毫升|升|倍|%|万|元|天|项|层|档))"),
    re.compile(r"(?:全球第一|销量第一|榜首|第一品牌|认证|专利|检测|医用|抗菌|除菌|杀菌|消毒|保鲜|保温|保冷|烘干|吸力|水压|效率提升|自动停机)"),
)
_NUMERIC_CLAIM_CHECK_RE = re.compile(r"\d")


def sanitize_visual_appearance_text(text: str) -> str:
    """Remove numbers, rankings, certifications, and efficacy terms while keeping visual descriptors."""
    cleaned = " ".join(text.strip().split())
    if not cleaned:
        return ""
    for pat in _NON_VISUAL_PHRASE_PATTERNS:
        cleaned = pat.sub("", cleaned)
    # Remove orphaned punctuation separators left behind after stripping claim clauses.
    cleaned = re.sub(r"\s*[,;，；|]+\s*(?=[,;，；|]|$)", "", cleaned)
    cleaned = re.sub(r"^\s*[,;，；|*·-]+\s*", "", cleaned)
    cleaned = re.sub(r"\s*[,;，；|*·-]+\s*$", "", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    return cleaned.strip()


def is_pure_visual_descriptor(text: str) -> bool:
    """Return True if a claim/note contains no digits, rankings, certs, or efficacy tokens."""
    stripped = text.strip()
    if not stripped:
        return False
    if _NUMERIC_CLAIM_CHECK_RE.search(stripped):
        return False
    return all(pat.search(stripped) is None for pat in _NON_VISUAL_PHRASE_PATTERNS)


class BoundProductIdentityMissingError(ValueError):
    """Raised when a bound video prompt drops its required product name."""


@dataclass(frozen=True, slots=True)
class ProductSubjectSpec:
    product_name: str
    category: str | None = None
    appearance_notes: str | None = None
    confirmed_specs: tuple[str, ...] = ()
    primary_image_url: str | None = None
    image_unavailable_reason: str | None = None
    primary_image_seamless_extension: bool = False


def is_usable_provider_image_url(url: str) -> bool:
    """Return True only for https:// URLs or base64 data:image/* URIs accepted by video providers."""
    cleaned = url.strip()
    if not cleaned or any(ch.isspace() for ch in cleaned):
        return False
    if cleaned.startswith("data:image/"):
        return ";base64," in cleaned
    parsed = urlparse(cleaned)
    return parsed.scheme == "https" and bool(parsed.netloc)


def select_verified_hygiene_record(
    brief: Mapping[str, Any] | None,
    *,
    selector_url: str | None = None,
    claim_checker: ProductImageClaimChecker | None = None,
) -> tuple[ProductImageHygieneRecord | None, bytes | None, str | None]:
    """Select an attested, byte-verifiable hygiene record; selector_url only picks among recorded entries."""
    src = brief or {}
    selector = selector_url.strip() if isinstance(selector_url, str) and selector_url.strip() else None
    saw_rejected = False
    saw_unattested = False

    hygiene_entries: list[Mapping[str, Any]] = []
    for key in ("product_image_hygiene", "cleaned_product_images"):
        raw_entries = src.get(key)
        if isinstance(raw_entries, Mapping):
            hygiene_entries.append(raw_entries)
        elif isinstance(raw_entries, (list, tuple)):
            for item in raw_entries:
                if isinstance(item, Mapping):
                    hygiene_entries.append(item)

    for entry in hygiene_entries:
        try:
            record = ProductImageHygieneRecord.from_mapping(entry)
        except ImageHygieneError as exc:
            if exc.code == IMAGE_CONTAINS_UNCONFIRMED_CLAIM:
                saw_rejected = True
            else:
                saw_unattested = True
            continue
        cleaned_url = (record.cleaned_image_url or "").strip()
        if selector is not None and cleaned_url != selector:
            continue
        check = enforce_product_image_hygiene(record, checker=claim_checker)
        if not check.passed:
            if (
                record.grade is AssetHygieneGrade.REJECT_INFOGRAPHIC
                or check.error_code == IMAGE_CONTAINS_UNCONFIRMED_CLAIM
            ):
                saw_rejected = True
            else:
                saw_unattested = True
            continue
        decoded = decode_image_data_uri(cleaned_url)
        if decoded is None:
            saw_unattested = True
            continue
        if hashlib.sha256(decoded).hexdigest() != record.cleaned_sha256:
            saw_unattested = True
            continue
        return record, decoded, None

    if saw_rejected and not saw_unattested:
        return None, None, IMAGE_CONTAINS_UNCONFIRMED_CLAIM
    return None, None, IMAGE_CLAIM_ATTESTATION_REQUIRED


def _select_primary_product_image_with_record(
    snapshot_images: Sequence[str] = (),
    brief: Mapping[str, Any] | None = None,
    *,
    claim_checker: ProductImageClaimChecker | None = None,
) -> tuple[str | None, str | None, ProductImageHygieneRecord | None]:
    """Select an attested, claim-clean primary product image URL and its exact hygiene record."""
    src = brief or {}
    saw_rejected = False
    saw_unattested = False

    hygiene_entries: list[Mapping[str, Any]] = []
    for key in ("product_image_hygiene", "cleaned_product_images"):
        raw_entries = src.get(key)
        if isinstance(raw_entries, Mapping):
            hygiene_entries.append(raw_entries)
        elif isinstance(raw_entries, (list, tuple)):
            for item in raw_entries:
                if isinstance(item, Mapping):
                    hygiene_entries.append(item)

    for entry in hygiene_entries:
        try:
            record = ProductImageHygieneRecord.from_mapping(entry)
        except ImageHygieneError as exc:
            if exc.code == IMAGE_CONTAINS_UNCONFIRMED_CLAIM:
                saw_rejected = True
            else:
                saw_unattested = True
            continue
        check = enforce_product_image_hygiene(record, checker=claim_checker)
        if not check.passed:
            if (
                record.grade is AssetHygieneGrade.REJECT_INFOGRAPHIC
                or check.error_code == IMAGE_CONTAINS_UNCONFIRMED_CLAIM
            ):
                saw_rejected = True
            else:
                saw_unattested = True
            continue
        cleaned_url = (record.cleaned_image_url or "").strip()
        if cleaned_url and is_usable_provider_image_url(cleaned_url):
            return cleaned_url, None, record
        saw_unattested = True

    if saw_rejected and not saw_unattested:
        return None, IMAGE_CONTAINS_UNCONFIRMED_CLAIM, None
    if saw_unattested:
        return None, IMAGE_CLAIM_ATTESTATION_REQUIRED, None

    candidates: list[str] = []
    for img in snapshot_images:
        if isinstance(img, str) and img.strip():
            candidates.append(img.strip())

    for list_key in ("product_images", "reference_images"):
        raw = src.get(list_key)
        if isinstance(raw, (list, tuple)):
            for item in raw:
                if isinstance(item, str) and item.strip():
                    candidates.append(item.strip())
    for single_key in ("product_image_url", "reference_image_url"):
        raw_single = src.get(single_key)
        if isinstance(raw_single, str) and raw_single.strip():
            candidates.append(raw_single.strip())

    if not candidates:
        return None, None, None
    for candidate in candidates:
        if is_usable_provider_image_url(candidate):
            # W6-I2: raw storefront/snapshot images MUST NOT pass straight into video models
            # without a verified ProductImageHygieneRecord attestation.
            return None, IMAGE_CLAIM_ATTESTATION_REQUIRED, None
    return None, "product_image_url_not_provider_accessible", None


def select_primary_product_image(
    snapshot_images: Sequence[str] = (),
    brief: Mapping[str, Any] | None = None,
    *,
    claim_checker: ProductImageClaimChecker | None = None,
) -> tuple[str | None, str | None]:
    """Select an attested, claim-clean primary product image URL; never pass through raw storefront images."""
    url, reason, _record = _select_primary_product_image_with_record(
        snapshot_images,
        brief,
        claim_checker=claim_checker,
    )
    return url, reason


def _is_safe_text(
    label: str,
    text: str,
    excluded_facts: Mapping[UUID, ProductFact],
) -> bool:
    if not text.strip():
        return False
    fields = [(label, text)]
    if validate_excluded_text(fields, excluded_facts):
        return False
    return not validate_prohibited_text(fields)


def _prioritized_confirmed_specs(
    selected_facts: Sequence[ProductFact],
    excluded_facts: Mapping[UUID, ProductFact],
) -> tuple[str, ...]:
    rank_by_type = {ctype: idx for idx, ctype in enumerate(_VISUAL_CLAIM_TYPE_PRIORITY)}
    eligible = [
        fact
        for fact in selected_facts
        if fact.status in _ELIGIBLE_FACT_STATUSES
        and fact.claim_type != "promotion"
        and fact.claim.strip()
        and _is_safe_text("confirmed_spec", fact.claim.strip(), excluded_facts)
    ]
    ordered = sorted(
        enumerate(eligible),
        key=lambda pair: (
            rank_by_type.get(pair[1].claim_type.strip().lower(), len(_VISUAL_CLAIM_TYPE_PRIORITY)),
            pair[0],
        ),
    )
    seen: set[str] = set()
    specs: list[str] = []
    for _idx, fact in ordered:
        claim = fact.claim.strip()
        if not is_pure_visual_descriptor(claim):
            continue
        norm = normalize_claim(claim)
        if not norm or norm in seen:
            continue
        seen.add(norm)
        specs.append(claim)
        if len(specs) >= _MAX_CONFIRMED_SPECS:
            break
    return tuple(specs)


def build_product_subject_spec(
    *,
    snapshot: ProductSnapshot | None,
    selected_facts: Sequence[ProductFact] = (),
    excluded_facts: Mapping[UUID, ProductFact] | None = None,
    brief: Mapping[str, Any] | None = None,
    is_bound: bool = False,
) -> ProductSubjectSpec | None:
    """Build a strictly fact-grounded product subject specification without fabricating details."""
    src_brief = brief or {}
    excluded = excluded_facts or {}
    product_name = ""
    if snapshot is not None and snapshot.title.strip():
        product_name = snapshot.title.strip()
    elif is_bound:
        raw_name = src_brief.get("product_name")
        if isinstance(raw_name, str) and raw_name.strip():
            product_name = raw_name.strip()
    if not product_name:
        return None

    category: str | None = None
    if snapshot is not None and snapshot.category_path:
        cat_joined = " / ".join(p.strip() for p in snapshot.category_path if p.strip())
        if cat_joined and _is_safe_text("category", cat_joined, excluded):
            category = cat_joined

    appearance_notes: str | None = None
    explicit_visual = src_brief.get("visual_appearance_description")
    if isinstance(explicit_visual, str) and explicit_visual.strip():
        sanitized_explicit = sanitize_visual_appearance_text(explicit_visual)
        if (
            sanitized_explicit
            and sanitized_explicit != product_name
            and _is_safe_text("appearance_notes", sanitized_explicit, excluded)
        ):
            appearance_notes = sanitized_explicit[:_MAX_APPEARANCE_NOTES_CHARS].rstrip()
    if appearance_notes is None and snapshot is not None and snapshot.description and snapshot.description.strip():
        desc = " ".join(snapshot.description.strip().split())
        if desc != product_name and _is_safe_text("appearance_notes", desc, excluded):
            sanitized_desc = sanitize_visual_appearance_text(desc)
            if sanitized_desc:
                appearance_notes = sanitized_desc[:_MAX_APPEARANCE_NOTES_CHARS].rstrip()

    confirmed_specs = _prioritized_confirmed_specs(selected_facts, excluded)
    snapshot_images = snapshot.images if snapshot is not None else ()
    primary_image_url, image_reason, primary_record = _select_primary_product_image_with_record(
        snapshot_images, src_brief
    )
    primary_image_seamless_extension = (
        bool(primary_record.seamless_extension) if primary_record is not None else False
    )
    return ProductSubjectSpec(
        product_name=product_name,
        category=category,
        appearance_notes=appearance_notes,
        confirmed_specs=confirmed_specs,
        primary_image_url=primary_image_url,
        image_unavailable_reason=image_reason,
        primary_image_seamless_extension=primary_image_seamless_extension,
    )


def build_product_appearance_lock(spec: ProductSubjectSpec) -> str:
    """Format the canonical, pure-visual appearance lock prefix shared by every shot in a project."""
    parts = [f"Product: {spec.product_name}"]
    if spec.category:
        parts.append(f"Category: {spec.category}")
    if spec.appearance_notes:
        cleaned_notes = sanitize_visual_appearance_text(spec.appearance_notes)
        if cleaned_notes:
            parts.append(f"Visual: {cleaned_notes}")
    visual_specs = [s for s in spec.confirmed_specs if is_pure_visual_descriptor(s)]
    if visual_specs:
        parts.append(f"Confirmed specs: {'；'.join(visual_specs)}")
    return "[" + " | ".join(parts) + "]"


def resolve_locked_appearance_text(
    spec: ProductSubjectSpec,
    *,
    brief: Mapping[str, Any] | None = None,
) -> str:
    """Reuse persisted brief.product_appearance_lock when valid and pure-visual, else recompute it."""
    raw = (brief or {}).get("product_appearance_lock")
    if isinstance(raw, str):
        cleaned = raw.strip()
        if cleaned and spec.product_name in cleaned:
            inner = cleaned.removeprefix("[").removesuffix("]")
            segments = [seg.strip() for seg in inner.split("|") if seg.strip()]
            rebuilt: list[str] = []
            for seg in segments:
                if seg.startswith(("Product:", "Category:")):
                    # Preserve product identity and category metadata verbatim.
                    rebuilt.append(seg)
                elif seg.startswith(("Visual:", "Appearance:")):
                    label, _sep, body = seg.partition(":")
                    sanitized = sanitize_visual_appearance_text(body)
                    if sanitized:
                        rebuilt.append(f"{label}: {sanitized}")
                elif seg.startswith("Confirmed specs:"):
                    _label, _sep, body = seg.partition(":")
                    items = [
                        item.strip()
                        for item in re.split(r"[；;]", body)
                        if item.strip() and is_pure_visual_descriptor(item.strip())
                    ]
                    if items:
                        rebuilt.append(f"Confirmed specs: {'；'.join(items)}")
                else:
                    sanitized = sanitize_visual_appearance_text(seg)
                    if sanitized:
                        rebuilt.append(sanitized)
            candidate = "[" + " | ".join(rebuilt) + "]" if rebuilt else ""
            if candidate and spec.product_name in candidate:
                return candidate
            return cleaned
    return build_product_appearance_lock(spec)


_LOCK_PRODUCT_NAME_RE = re.compile(r"\b(?:Product|Brand context)\s*:\s*([^|—\]]+)")


def extract_product_name_from_lock(appearance_lock: str) -> str | None:
    """Extract the product name from a canonical appearance or brand-context lock string."""
    match = _LOCK_PRODUCT_NAME_RE.search(appearance_lock)
    if match is None:
        return None
    name = match.group(1).strip()
    return name or None


def build_minimal_product_context_lock(
    *,
    product_name: str,
    mode: Literal["absent", "concealed"],
) -> str:
    """Build a minimal identity-only lock without Visual/Confirmed specs for absent or concealed shots."""
    cleaned_name = product_name.strip()
    if not cleaned_name:
        raise BoundProductIdentityMissingError("Bound product_name must not be blank.")
    if mode == "absent":
        return f"[Brand context: {cleaned_name} — the product does not appear in this shot]"
    if mode == "concealed":
        return (
            f"[Brand context: {cleaned_name} — worn fully concealed under opaque clothing, "
            "no device visible]"
        )
    raise ValueError(f"Unsupported minimal lock mode: {mode!r}")


def compose_bound_video_prompt(
    *,
    base_prompt: str,
    appearance_lock: str,
    product_name: str,
    max_length: int = 5000,
) -> str:
    """Prepend the project appearance lock idempotently and assert product_name presence."""
    lock = appearance_lock.strip()
    body = base_prompt.strip()
    required_name = product_name.strip()
    if not required_name:
        raise BoundProductIdentityMissingError("Bound product_name must not be blank.")
    if not lock or required_name not in lock:
        raise BoundProductIdentityMissingError(
            "Appearance lock must include the bound product name."
        )
    if body.startswith(lock):
        final_prompt = body[:max_length].strip()
    elif not body:
        final_prompt = lock[:max_length].strip()
    else:
        available_for_body = max_length - len(lock) - 1
        if available_for_body <= 0:
            final_prompt = lock[:max_length].strip()
        else:
            final_prompt = f"{lock} {body[:available_for_body].rstrip()}".strip()
    if required_name not in final_prompt:
        raise BoundProductIdentityMissingError(
            f"Final video prompt is missing bound product name: {required_name!r}."
        )
    return final_prompt
