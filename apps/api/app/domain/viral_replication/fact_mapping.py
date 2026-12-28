"""Fact mapping from reference claim candidates to seller confirmed/locked facts (B7 / AD-10)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from app.domain.products.entities import FactStatus, ProductFact
from app.domain.scripts.validation import normalize_claim
from app.domain.viral_replication.originality import hash_claim_token


class UnconfirmedFactBindingError(ValueError):
    code = "FACT_UNCONFIRMED"


@dataclass(frozen=True, slots=True)
class MappedClaimEntry:
    claim_id: str
    disposition: str  # "bind" | "unsupported"
    fact_id: str | None
    fact_status: str | None
    reason: str
    source_start_seconds: float
    source_end_seconds: float


@dataclass(frozen=True, slots=True)
class FactMappingResult:
    entries: tuple[MappedClaimEntry, ...]
    bound_fact_ids: tuple[UUID, ...]
    excluded_fact_ids: tuple[UUID, ...]
    unsupported_labels: tuple[str, ...]

    def to_summary(self) -> dict[str, Any]:
        return {
            "bound_count": len(self.bound_fact_ids),
            "excluded_count": len(self.excluded_fact_ids),
            "unsupported_count": len(self.unsupported_labels),
            "unsupported_claims": list(self.unsupported_labels),
            "mappings": [
                {
                    "claim_id": e.claim_id,
                    "disposition": e.disposition,
                    "fact_id": e.fact_id,
                    "fact_status": e.fact_status,
                    "reason": e.reason,
                    "start_seconds": e.source_start_seconds,
                    "end_seconds": e.source_end_seconds,
                }
                for e in self.entries
            ],
        }


def validate_selected_fact_ids_confirmed(
    *,
    selected_fact_ids: Sequence[UUID],
    excluded_fact_ids: Sequence[UUID],
    snapshot_facts: Mapping[UUID, ProductFact],
    snapshot_id: UUID,
) -> tuple[tuple[UUID, ...], tuple[UUID, ...]]:
    """Strictly reject proposed/rejected/missing/wrong-snapshot selected facts."""
    if not selected_fact_ids:
        raise UnconfirmedFactBindingError("At least one confirmed or locked fact must be selected.")
    selected_set = set(selected_fact_ids)
    excluded_set = set(excluded_fact_ids)
    if selected_set & excluded_set:
        raise UnconfirmedFactBindingError("selected_fact_ids and excluded_fact_ids must not overlap.")

    for fid in selected_fact_ids:
        fact = snapshot_facts.get(fid)
        if fact is None:
            raise UnconfirmedFactBindingError(f"Selected fact {fid} does not exist in snapshot.")
        if fact.snapshot_id != snapshot_id:
            raise UnconfirmedFactBindingError(f"Selected fact {fid} belongs to another snapshot.")
        if fact.status not in {FactStatus.CONFIRMED, FactStatus.LOCKED}:
            raise UnconfirmedFactBindingError(
                f"Fact {fid} has status '{fact.status.value}'; only confirmed/locked facts are allowed."
            )
    return tuple(dict.fromkeys(selected_fact_ids)), tuple(dict.fromkeys(excluded_fact_ids))


def map_reference_claims_to_facts(
    *,
    claim_candidates: Sequence[Mapping[str, Any]],
    selected_facts: Mapping[UUID, ProductFact],
    excluded_fact_ids: Sequence[UUID] = (),
    hmac_key: bytes | None = None,
) -> FactMappingResult:
    """Map reference claim candidates to confirmed/locked seller facts without fabrication.

    Never binds unrelated facts by claim_type alone. A candidate matches only by exact
    keyed claim_hash or normalized claim text; otherwise it is marked ``unsupported``.
    """
    excluded_set = set(excluded_fact_ids)
    eligible_facts = [
        fact
        for fid, fact in selected_facts.items()
        if fid not in excluded_set and fact.status in {FactStatus.CONFIRMED, FactStatus.LOCKED}
    ]
    norm_to_fact: dict[str, ProductFact] = {
        normalize_claim(fact.claim): fact for fact in eligible_facts if normalize_claim(fact.claim)
    }
    hash_to_fact: dict[str, ProductFact] = {
        hash_claim_token(fact.claim, hmac_key=hmac_key): fact
        for fact in eligible_facts
        if normalize_claim(fact.claim)
    }

    entries: list[MappedClaimEntry] = []
    bound_ids: list[UUID] = []
    unsupported_labels: list[str] = []

    for idx, candidate in enumerate(claim_candidates, start=1):
        claim_id = str(candidate.get("claim_id") or f"claim-{idx:02d}")
        start_s = float(candidate.get("start_seconds") or 0.0)
        end_s = float(candidate.get("end_seconds") or max(start_s + 0.5, 0.5))
        cand_hash = str(candidate.get("claim_hash") or "").strip().lower()
        cand_norm = normalize_claim(str(candidate.get("normalized_hint") or ""))

        matched: ProductFact | None = None
        if cand_hash and cand_hash in hash_to_fact:
            matched = hash_to_fact[cand_hash]
        elif cand_norm and cand_norm in norm_to_fact:
            matched = norm_to_fact[cand_norm]

        if matched is not None:
            if matched.id not in bound_ids:
                bound_ids.append(matched.id)
            entries.append(
                MappedClaimEntry(
                    claim_id=claim_id,
                    disposition="bind",
                    fact_id=str(matched.id),
                    fact_status=matched.status.value,
                    reason="matched_confirmed_seller_fact",
                    source_start_seconds=start_s,
                    source_end_seconds=end_s,
                )
            )
        else:
            label = f"无法支持（{start_s:.1f}s-{end_s:.1f}s 宣称）"
            unsupported_labels.append(label)
            entries.append(
                MappedClaimEntry(
                    claim_id=claim_id,
                    disposition="unsupported",
                    fact_id=None,
                    fact_status=None,
                    reason="no_matching_confirmed_fact",
                    source_start_seconds=start_s,
                    source_end_seconds=end_s,
                )
            )

    # Ensure every explicitly selected confirmed/locked fact is still bound if no candidate matched.
    if not bound_ids and eligible_facts:
        for idx, fact in enumerate(eligible_facts, start=1):
            bound_ids.append(fact.id)
            entries.append(
                MappedClaimEntry(
                    claim_id=f"seller-fact-{idx:02d}",
                    disposition="bind",
                    fact_id=str(fact.id),
                    fact_status=fact.status.value,
                    reason="seller_selected_confirmed_fact",
                    source_start_seconds=0.0,
                    source_end_seconds=0.0,
                )
            )

    return FactMappingResult(
        entries=tuple(entries),
        bound_fact_ids=tuple(bound_ids),
        excluded_fact_ids=tuple(dict.fromkeys(excluded_fact_ids)),
        unsupported_labels=tuple(unsupported_labels),
    )
