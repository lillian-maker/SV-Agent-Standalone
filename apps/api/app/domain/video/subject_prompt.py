"""Pure product identity injection, reference image selection, and appearance lock helpers (W5-FIX8)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse
from uuid import UUID

from app.domain.products.entities import FactStatus, ProductFact, ProductSnapshot
from app.domain.scripts.validation import (
    normalize_claim,
    validate_excluded_text,
    validate_prohibited_text,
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
_MAX_APPEARANCE_NOTES_CHARS = 120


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


def is_usable_provider_image_url(url: str) -> bool:
    """Return True only for https:// URLs or base64 data:image/* URIs accepted by video providers."""
    cleaned = url.strip()
    if not cleaned or any(ch.isspace() for ch in cleaned):
        return False
    if cleaned.startswith("data:image/"):
        return ";base64," in cleaned
    parsed = urlparse(cleaned)
    return parsed.scheme == "https" and bool(parsed.netloc)


def select_primary_product_image(
    snapshot_images: Sequence[str] = (),
    brief: Mapping[str, Any] | None = None,
) -> tuple[str | None, str | None]:
    """Select the primary provider-usable product image URL, or return a fallback reason."""
    candidates: list[str] = []
    for img in snapshot_images:
        if isinstance(img, str) and img.strip():
            candidates.append(img.strip())

    src = brief or {}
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
        return None, None
    for candidate in candidates:
        if is_usable_provider_image_url(candidate):
            return candidate, None
    return None, "product_image_url_not_provider_accessible"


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
    if snapshot is not None and snapshot.description and snapshot.description.strip():
        desc = " ".join(snapshot.description.strip().split())
        if (
            desc != product_name
            and _is_safe_text("appearance_notes", desc, excluded)
        ):
            appearance_notes = desc[:_MAX_APPEARANCE_NOTES_CHARS].rstrip()

    confirmed_specs = _prioritized_confirmed_specs(selected_facts, excluded)
    snapshot_images = snapshot.images if snapshot is not None else ()
    primary_image_url, image_reason = select_primary_product_image(snapshot_images, src_brief)
    return ProductSubjectSpec(
        product_name=product_name,
        category=category,
        appearance_notes=appearance_notes,
        confirmed_specs=confirmed_specs,
        primary_image_url=primary_image_url,
        image_unavailable_reason=image_reason,
    )


def build_product_appearance_lock(spec: ProductSubjectSpec) -> str:
    """Format the canonical, reusable appearance lock prefix shared by every shot in a project."""
    parts = [f"Product: {spec.product_name}"]
    if spec.category:
        parts.append(f"Category: {spec.category}")
    if spec.appearance_notes:
        parts.append(f"Appearance: {spec.appearance_notes}")
    if spec.confirmed_specs:
        parts.append(f"Confirmed specs: {'；'.join(spec.confirmed_specs)}")
    return "[" + " | ".join(parts) + "]"


def resolve_locked_appearance_text(
    spec: ProductSubjectSpec,
    *,
    brief: Mapping[str, Any] | None = None,
) -> str:
    """Reuse persisted brief.product_appearance_lock verbatim when valid, else compute it."""
    raw = (brief or {}).get("product_appearance_lock")
    if isinstance(raw, str):
        cleaned = raw.strip()
        if cleaned and spec.product_name in cleaned:
            return cleaned
    return build_product_appearance_lock(spec)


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
