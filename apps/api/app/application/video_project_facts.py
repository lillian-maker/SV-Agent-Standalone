"""Application service helpers for binding video projects to product fact snapshots."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.repositories import ProductRepository
from app.application.products import ProductNotFoundError
from app.domain.products.entities import FactStatus, ProductFact
from app.domain.video.fact_gate import FactSnapshotBundle
from app.domain.video.projects import (
    FactBindingMode,
    FactBindingRequired,
    FactSelectionInvalid,
    FactSnapshotMismatch,
    FactSnapshotNotReady,
    FactStateDegraded,
    VideoProject,
)
from app.domain.video.scenes import SceneKey, scene_definition

_ELIGIBLE_STATUSES = frozenset({FactStatus.CONFIRMED, FactStatus.LOCKED})


@dataclass(frozen=True, slots=True)
class ResolvedFactBinding:
    mode: FactBindingMode
    product_id: UUID | None = None
    fact_snapshot_id: UUID | None = None
    selected_fact_ids: tuple[UUID, ...] = ()
    excluded_fact_ids: tuple[UUID, ...] = ()


async def resolve_and_validate_binding(
    session: AsyncSession,
    *,
    scene: SceneKey,
    product_id: UUID | None,
    fact_snapshot_id: UUID | None,
    selected_fact_ids: Sequence[UUID] | None = None,
    excluded_fact_ids: Sequence[UUID] = (),
) -> ResolvedFactBinding:
    """Resolve and validate a new video project's fact binding within the active tenant."""
    if product_id is None and fact_snapshot_id is None:
        if scene_definition(scene).fact_binding_required:
            raise FactBindingRequired(
                f"Scene {scene.value} requires both product_id and fact_snapshot_id "
                "bound to confirmed or locked product facts."
            )
        if selected_fact_ids or excluded_fact_ids:
            raise FactSelectionInvalid(
                "selected_fact_ids and excluded_fact_ids require a bound product snapshot."
            )
        return ResolvedFactBinding(mode=FactBindingMode.EXEMPT)

    if product_id is None or fact_snapshot_id is None:
        raise FactBindingRequired(
            "Both product_id and fact_snapshot_id must be provided together."
        )

    products = ProductRepository(session)
    # Tenant-scoped lookup: missing or cross-tenant product/snapshot both raise
    # ProductNotFoundError so callers cannot probe another tenant's resources.
    latest_snapshot = await products.get_latest_snapshot(product_id)
    snapshot = await products.get_snapshot(fact_snapshot_id)
    if latest_snapshot is None or snapshot is None:
        raise ProductNotFoundError("The requested product does not exist.")
    if snapshot.source_id != product_id:
        raise FactSnapshotMismatch(
            "fact_snapshot_id does not belong to the specified product_id."
        )

    all_facts = list(await products.list_facts(snapshot.id))
    facts_by_id = {fact.id: fact for fact in all_facts}

    excluded_list = list(excluded_fact_ids)
    if len(set(excluded_list)) != len(excluded_list):
        raise FactSelectionInvalid("excluded_fact_ids must not contain duplicates.")
    for excluded_id in excluded_list:
        excluded_fact = facts_by_id.get(excluded_id)
        if excluded_fact is None:
            raise FactSelectionInvalid(
                "All excluded_fact_ids must belong to the bound fact snapshot."
            )
        if excluded_fact.claim_type == "promotion":
            raise FactSelectionInvalid(
                "Promotion facts cannot be placed in excluded_fact_ids."
            )
    excluded_set = set(excluded_list)

    if selected_fact_ids is None:
        chosen = [
            fact.id
            for fact in all_facts
            if fact.claim_type != "promotion"
            and fact.status in _ELIGIBLE_STATUSES
            and fact.id not in excluded_set
        ]
        if not chosen:
            raise FactSnapshotNotReady(
                "The selected snapshot has no confirmed or locked product facts. "
                f"Confirm at least one fact at /products/{product_id}.",
                product_id=product_id,
            )
        return ResolvedFactBinding(
            mode=FactBindingMode.BOUND,
            product_id=product_id,
            fact_snapshot_id=snapshot.id,
            selected_fact_ids=tuple(chosen),
            excluded_fact_ids=tuple(excluded_list),
        )

    selected_list = list(selected_fact_ids)
    if not selected_list:
        raise FactSelectionInvalid("selected_fact_ids must not be empty when provided.")
    if len(set(selected_list)) != len(selected_list):
        raise FactSelectionInvalid("selected_fact_ids must not contain duplicates.")
    if set(selected_list) & excluded_set:
        raise FactSelectionInvalid(
            "selected_fact_ids and excluded_fact_ids must be disjoint."
        )
    for selected_id in selected_list:
        fact = facts_by_id.get(selected_id)
        if fact is None:
            raise FactSelectionInvalid(
                "All selected_fact_ids must belong to the bound fact snapshot."
            )
        if fact.claim_type == "promotion":
            raise FactSelectionInvalid(
                "Promotion facts cannot be bound via selected_fact_ids."
            )
        if fact.status not in _ELIGIBLE_STATUSES:
            raise FactSnapshotNotReady(
                f"Fact {selected_id} has status '{fact.status.value}'; only confirmed or "
                f"locked facts may be bound. Confirm it at /products/{product_id}.",
                product_id=product_id,
            )

    return ResolvedFactBinding(
        mode=FactBindingMode.BOUND,
        product_id=product_id,
        fact_snapshot_id=snapshot.id,
        selected_fact_ids=tuple(selected_list),
        excluded_fact_ids=tuple(excluded_list),
    )


async def verify_bound_facts_for_update(
    session: AsyncSession,
    project: VideoProject,
) -> FactSnapshotBundle | None:
    """Lock and re-verify every bound fact inside the caller's transaction.

    Facts are locked in sorted UUID order to prevent deadlocks across concurrent
    runs and transitions. Legacy unbound and FAST exempt projects return None.
    """
    if project.fact_binding_mode is not FactBindingMode.BOUND:
        return None
    if project.product_id is None or project.fact_snapshot_id is None:
        raise FactStateDegraded(
            "Bound video project is missing product_id or fact_snapshot_id.",
            product_id=project.product_id or UUID(int=0),
            fact_snapshot_id=project.fact_snapshot_id or UUID(int=0),
            degraded_facts=(),
        )

    products = ProductRepository(session)
    snapshot = await products.get_snapshot(project.fact_snapshot_id)
    if snapshot is None or snapshot.source_id != project.product_id:
        raise FactStateDegraded(
            "Bound fact snapshot is unavailable for this tenant.",
            product_id=project.product_id,
            fact_snapshot_id=project.fact_snapshot_id,
            degraded_facts=(
                {
                    "fact_id": None,
                    "claim": None,
                    "status": "snapshot_unavailable",
                },
            ),
        )

    ordered_ids = list(project.selected_fact_ids)
    # Lock facts in deterministic UUID order to avoid deadlocks with concurrent transitions.
    locked_selected = await products.get_facts(sorted(ordered_ids), for_update=True)
    all_facts = await products.list_facts(snapshot.id)
    all_facts_map: dict[UUID, ProductFact] = {item.id: item for item in all_facts}
    all_facts_map.update(locked_selected)

    degraded: list[dict[str, Any]] = []
    selected_map: dict[UUID, ProductFact] = {}
    for fact_id in ordered_ids:
        fact = locked_selected.get(fact_id)
        if fact is None:
            degraded.append(
                {
                    "fact_id": str(fact_id),
                    "claim": None,
                    "status": "missing",
                }
            )
            continue
        if fact.snapshot_id != project.fact_snapshot_id:
            degraded.append(
                {
                    "fact_id": str(fact_id),
                    "claim": fact.claim,
                    "status": "wrong_snapshot",
                }
            )
            continue
        if fact.status not in _ELIGIBLE_STATUSES:
            degraded.append(
                {
                    "fact_id": str(fact_id),
                    "claim": fact.claim,
                    "status": fact.status.value,
                }
            )
            continue
        selected_map[fact_id] = fact

    if degraded:
        summary = ", ".join(
            f"{item['fact_id']} ({item['status']})" for item in degraded
        )
        raise FactStateDegraded(
            f"Bound product facts are no longer confirmed or locked: {summary}. "
            f"Confirm them at /products/{project.product_id} before continuing.",
            product_id=project.product_id,
            fact_snapshot_id=project.fact_snapshot_id,
            degraded_facts=tuple(degraded),
        )

    excluded_map: dict[UUID, ProductFact] = {
        fact_id: all_facts_map[fact_id]
        for fact_id in project.excluded_fact_ids
        if fact_id in all_facts_map
    }
    return FactSnapshotBundle(
        product_id=project.product_id,
        snapshot=snapshot,
        selected_facts=selected_map,
        excluded_facts=excluded_map,
        all_snapshot_facts=all_facts_map,
    )


async def load_pending_product_confirmed_bundle(
    session: AsyncSession,
    project: VideoProject,
) -> FactSnapshotBundle | None:
    """Resolve live confirmed non-promotion facts for EXEMPT projects carrying pending_product_id.

    Avoids mutating migration 0026's immutable binding columns on video_projects:
    - If ``brief.pending_product_id`` is absent, returns None.
    - If the product has zero confirmed/locked non-promotion facts, raises
      ``FactStateDegraded``/``FactNotConfirmed`` semantics (code ``FACT_NOT_CONFIRMED``).
    - Once the seller confirms >=1 fact, returns a live FactSnapshotBundle so
      SCRIPTS / TTS_AUDIO / ASSEMBLE_FINAL all run strictly through ``fact_gate``
      using ONLY the confirmed facts while putting unconfirmed facts in ``excluded_facts``.
    """
    raw_pid = project.brief.get("pending_product_id")
    if not isinstance(raw_pid, str) or not raw_pid.strip():
        return None
    try:
        pending_pid = UUID(raw_pid.strip())
    except ValueError:
        return None

    products = ProductRepository(session)
    snapshot = await products.get_latest_snapshot(pending_pid)
    if snapshot is None:
        return None
    all_facts = await products.list_facts(snapshot.id)
    all_facts_map: dict[UUID, ProductFact] = {item.id: item for item in all_facts}
    selected_map: dict[UUID, ProductFact] = {}
    excluded_map: dict[UUID, ProductFact] = {}
    for fact in all_facts:
        if fact.claim_type != "promotion" and fact.status in _ELIGIBLE_STATUSES:
            selected_map[fact.id] = fact
        else:
            excluded_map[fact.id] = fact
    if not selected_map:
        return FactSnapshotBundle(
            product_id=pending_pid,
            snapshot=snapshot,
            selected_facts={},
            excluded_facts=excluded_map,
            all_snapshot_facts=all_facts_map,
        )
    return FactSnapshotBundle(
        product_id=pending_pid,
        snapshot=snapshot,
        selected_facts=selected_map,
        excluded_facts=excluded_map,
        all_snapshot_facts=all_facts_map,
    )
