"""Batch variant expansion, full-input shared-artifact dedup, owner handoff & pause/resume (B8).

Rules (Coordinator approval M2=A, Q2=A + PR #13 rework items #4-#9, #17):
- Only confirmed/locked non-promotion product facts may be used in batch variants.
- `input_digest` covers ALL generation inputs for the artifact kind; any single difference
  prevents sharing.
- Both `video_clip` AND `tts` shared artifacts are deduplicated at quote time AND reused at
  execution time (0 credits on reuse), so SUM(settled) == estimate.
- Variant projects are created in `draft` (queued) and promoted up to the tenant's effective
  `max_concurrent_projects`; queued variants occupy 0 active project slots.
- 15s targets generate 3 × 5s shots; 30s targets generate 6 × 5s shots, using the scene's
  configured `video_route(...)` primary model and valid model resolution token.
- Owner handoff occurs ONLY before the shared artifact succeeds AND ONLY if the owner has no
  accepted/unreconciled provider submit attempt. Once succeeded/settled, cancelling the Owner
  does NOT refund that entry and Consumers keep reusing it.
- Owner waiver/freeze blocks every Consumer project's delivery (handled via lineage in
  `PointsLedgerService.is_project_artifact_blocked`).
- Mid-run `InsufficientCreditsError` or `QUOTA_*` pauses the batch without failing shots;
  `resume_batch` resumes pending variants after top-up.
"""

from __future__ import annotations

import itertools
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Integer, cast, exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.db.batch_quota_models import (
    BatchSharedArtifactRecord,
    VideoBatchRecord,
    VideoBatchStreamEventRecord,
)
from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.tenant_guard import SYSTEM_QUERY_EXECUTION_OPTION, tenant_scope
from app.adapters.db.tenant_quota_repository import TenantQuotaRepository
from app.adapters.db.video_project_models import VideoProjectRecord
from app.adapters.db.video_project_outbox_repository import VideoProjectOutboxRepository
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.db.video_project_submit_repository import VideoProjectSubmitRepository
from app.adapters.db.video_shot_models import (
    VideoProjectShotRecord,
    VideoProjectShotVersionRecord,
)
from app.adapters.db.video_shot_repository import VideoShotRepository
from app.application.fair_scheduler import QUEUE_VIDEO_BATCH
from app.application.points_ledger import PointsLedgerService
from app.application.products import ProductNotFoundError
from app.application.tenant_quotas import TenantQuotaService
from app.application.video_project_facts import resolve_and_validate_binding
from app.domain.billing.sell_price_card import (
    DEFAULT_B8_SELL_PRICE_CARD_VERSION,
    load_sell_price_card_registry,
)
from app.domain.common.canonical import canonical_digest
from app.domain.video.aspect_ratio import ALLOWED_ASPECT_RATIOS, resolve_output_dimensions
from app.domain.video.consistency import resolve_provider_duration
from app.domain.video.contracts import video_model, video_route
from app.domain.video.projects import (
    FactBindingMode,
    FactSelectionInvalid,
    FactSnapshotNotReady,
    VideoProject,
    VideoProjectStatus,
    VideoStepStatus,
)
from app.domain.video.scenes import (
    DEFAULT_TTS_MODEL,
    DEFAULT_TTS_PROVIDER,
    SceneKey,
    StepKey,
)
from app.domain.video.shots import (
    ShotStatus,
    TransitionType,
    VideoShot,
    VideoShotVersion,
)
from app.domain.video.stream_events import _walk_sanitize_check
from app.observability.metrics import METRICS_REGISTRY
from app.ports.points_ledger import InsufficientCreditsError
from app.settings import settings

_TERMINAL_BATCH_STATUSES = frozenset({"completed", "partial_completed", "failed", "cancelled"})
_ACTIVE_SHOT_STATUSES = frozenset({"pending", "generating"})
_DEFAULT_TTS_MODEL = DEFAULT_TTS_MODEL
_DEFAULT_TTS_PROVIDER = DEFAULT_TTS_PROVIDER
_DEFAULT_VIDEO_PROVIDER = "tokenhub"
_DEFAULT_TTS_SPEED = 1.0
_DEFAULT_LANGUAGE = "zh-CN"
_DEFAULT_BATCH_SHOT_DURATION = 5


class VideoBatchError(Exception):
    def __init__(self, code: str, http_status: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.http_status = http_status


@dataclass(frozen=True, slots=True)
class NormalizedVariantSpec:
    label: str
    hook: str
    selected_fact_ids: tuple[UUID, ...]
    style: str
    aspect_ratio: str


@dataclass(frozen=True, slots=True)
class PlannedBatchShot:
    position: int
    duration_seconds: int
    provider_duration_seconds: int
    model_id: str
    video_provider: str
    resolution: str
    tts_model: str
    tts_provider: str
    voice_id: str
    visual_prompt: str
    voiceover_text: str
    caption_text: str
    video_digest: str
    tts_digest: str


@dataclass(frozen=True, slots=True)
class SharedArtifactDecision:
    artifact_id: UUID
    artifact_kind: str
    status: str
    reused: bool
    should_generate: bool
    wait_for_owner: bool
    owner_timed_out: bool = False
    handed_off_from: UUID | None = None
    storage_path: str | None = None
    sha256: str | None = None
    duration_seconds: float | None = None


def _default_batch_voice_id(voice_id: str | None) -> str:
    cleaned = (voice_id or settings.tencent_mps_voice_id or "voice-warm-zh-1").strip()
    return cleaned or "voice-warm-zh-1"


def _provider_resolution_for_tier(model_id: str, quality_tier: str) -> str:
    spec = video_model(model_id)
    tier = quality_tier.strip().lower()
    if tier == "high":
        for cand in ("1080p", "2K", "4k"):
            if cand in spec.resolutions:
                return cand
    for cand in ("768P", "720p", "540p"):
        if cand in spec.resolutions:
            return cand
    return spec.resolutions[0]


def _shot_durations_for_target(target_duration_seconds: int) -> list[int]:
    """Return 5s shot slots totaling target_duration_seconds (15s -> 3 shots, 30s -> 6 shots)."""
    total = int(target_duration_seconds)
    count = max(1, total // _DEFAULT_BATCH_SHOT_DURATION)
    return [_DEFAULT_BATCH_SHOT_DURATION] * count


def compute_shared_artifact_digest(
    artifact_kind: str,
    inputs: Mapping[str, Any],
) -> str:
    """Compute canonical SHA-256 over ALL generation inputs for a shared artifact.

    Any difference in prompt, model, provider, resolution, aspect_ratio, duration, seed,
    voiceover_text, voice_id, tts_speed, language, style, keyframe_digest, or camera_motion
    produces a distinct digest and prevents sharing.
    """
    canonical_payload: dict[str, Any]
    if artifact_kind == "tts":
        raw_speed = inputs.get("tts_speed", "1.00")
        try:
            speed_str = f"{float(raw_speed):.2f}"
        except (TypeError, ValueError):
            speed_str = str(raw_speed).strip()
        canonical_payload = {
            "artifact_kind": "tts",
            "voiceover_text": str(inputs.get("voiceover_text") or "").strip(),
            "voice_id": str(inputs.get("voice_id") or "").strip(),
            "tts_speed": speed_str,
            "language": str(inputs.get("language") or _DEFAULT_LANGUAGE).strip(),
            "tts_model": str(inputs.get("tts_model") or "").strip(),
            "provider": str(inputs.get("provider") or "").strip(),
        }
    elif artifact_kind == "video_clip":
        canonical_payload = {
            "artifact_kind": "video_clip",
            "prompt": str(inputs.get("prompt") or "").strip(),
            "model": str(inputs.get("model") or "").strip(),
            "provider": str(inputs.get("provider") or "").strip(),
            "resolution": str(inputs.get("resolution") or "").strip(),
            "aspect_ratio": str(inputs.get("aspect_ratio") or "").strip(),
            "duration_seconds": int(inputs.get("duration_seconds") or 0),
            "seed": inputs.get("seed"),
            "style": str(inputs.get("style") or "").strip(),
            "keyframe_digest": str(inputs.get("keyframe_digest") or "").strip(),
            "camera_motion": str(inputs.get("camera_motion") or "").strip(),
        }
    elif artifact_kind == "keyframe":
        canonical_payload = {
            "artifact_kind": "keyframe",
            "prompt": str(inputs.get("prompt") or "").strip(),
            "model": str(inputs.get("model") or "").strip(),
            "provider": str(inputs.get("provider") or "").strip(),
            "resolution": str(inputs.get("resolution") or "").strip(),
            "aspect_ratio": str(inputs.get("aspect_ratio") or "").strip(),
            "seed": inputs.get("seed"),
            "style": str(inputs.get("style") or "").strip(),
        }
    else:
        raise ValueError(f"Unsupported shared artifact kind: {artifact_kind!r}")
    return canonical_digest(canonical_payload)


def expand_variant_specs(
    *,
    variants: Sequence[Mapping[str, Any]] | None = None,
    hooks: Sequence[str] | None = None,
    fact_subsets: Sequence[Sequence[UUID | str]] | None = None,
    styles: Sequence[str] | None = None,
    aspect_ratios: Sequence[str] | None = None,
    default_fact_ids: Sequence[UUID] = (),
) -> list[NormalizedVariantSpec]:
    """Deterministically expand explicit variants or Cartesian matrix."""
    out: list[NormalizedVariantSpec] = []
    if variants:
        for idx, raw in enumerate(variants, start=1):
            label = str(raw.get("label") or f"v{idx}").strip()[:80]
            hook = str(raw.get("hook") or "").strip()[:200]
            style = str(raw.get("style") or "default").strip()[:80]
            ratio = str(raw.get("aspect_ratio") or "9:16").strip()
            raw_fids = raw.get("selected_fact_ids") or ()
            try:
                fids = tuple(UUID(str(fid)) for fid in raw_fids)
            except ValueError as exc:
                raise VideoBatchError(
                    "BATCH_INVALID_SPEC", 422, f"Invalid fact UUID in variant {label!r}."
                ) from exc
            if not hook or not fids or ratio not in ALLOWED_ASPECT_RATIOS:
                raise VideoBatchError(
                    "BATCH_INVALID_SPEC",
                    422,
                    f"Variant {label!r} requires hook, selected_fact_ids, and valid aspect_ratio.",
                )
            out.append(
                NormalizedVariantSpec(
                    label=label,
                    hook=hook,
                    selected_fact_ids=fids,
                    style=style,
                    aspect_ratio=ratio,
                )
            )
        return out

    hook_list = [h.strip()[:200] for h in (hooks or ()) if str(h).strip()]
    style_list = [s.strip()[:80] for s in (styles or ("标准",)) if str(s).strip()] or ["标准"]
    ratio_list = [str(r).strip() for r in (aspect_ratios or ("9:16",)) if str(r).strip()]
    for r in ratio_list:
        if r not in ALLOWED_ASPECT_RATIOS:
            raise VideoBatchError(
                "BATCH_INVALID_SPEC", 422, f"Unsupported aspect ratio {r!r}."
            )
    subset_list: list[tuple[UUID, ...]] = []
    if fact_subsets:
        for subset in fact_subsets:
            try:
                parsed = tuple(UUID(str(fid)) for fid in subset)
            except ValueError as exc:
                raise VideoBatchError(
                    "BATCH_INVALID_SPEC", 422, "Invalid fact UUID in fact_subsets."
                ) from exc
            if not parsed:
                raise VideoBatchError(
                    "BATCH_INVALID_SPEC", 422, "fact_subsets entries must be non-empty."
                )
            subset_list.append(parsed)
    elif default_fact_ids:
        subset_list = [tuple(default_fact_ids)]

    if not hook_list or not subset_list:
        raise VideoBatchError(
            "BATCH_INVALID_SPEC",
            422,
            "Provide either explicit variants[] or hooks + confirmed fact_subsets.",
        )

    for idx, (hook, fids, style, ratio) in enumerate(
        itertools.product(hook_list, subset_list, style_list, ratio_list), start=1
    ):
        out.append(
            NormalizedVariantSpec(
                label=f"v{idx}-{ratio.replace(':', 'x')}-{style[:16]}",
                hook=hook,
                selected_fact_ids=fids,
                style=style,
                aspect_ratio=ratio,
            )
        )
    return out


async def _append_batch_event(
    session: AsyncSession,
    *,
    batch: VideoBatchRecord,
    event_type: str,
    payload: dict[str, Any],
    now: datetime | None = None,
) -> int:
    _walk_sanitize_check(payload, path="payload")
    current = now or datetime.now(UTC)
    next_seq = int(batch.latest_stream_event_seq or 0) + 1
    batch.latest_stream_event_seq = next_seq
    batch.updated_at = current
    session.add(
        VideoBatchStreamEventRecord(
            batch_id=batch.id,
            sequence=next_seq,
            event_type=event_type[:64],
            payload=payload,
            occurred_at=current,
        )
    )
    await session.flush()
    return next_seq


def _variant_shot_plan(
    spec: NormalizedVariantSpec,
    *,
    target_duration_seconds: int,
    quality_tier: str,
    voice_id: str | None,
    facts_text_by_id: Mapping[UUID, str],
) -> list[PlannedBatchShot]:
    """Build deterministic multi-shot plan using configured model routing (3×5s for 15s, 6×5s for 30s)."""
    model_id = video_route(SceneKey.S1_PRODUCT_DIRECT).primary
    provider_res = _provider_resolution_for_tier(model_id, quality_tier)
    resolved_voice_id = _default_batch_voice_id(voice_id)
    fact_claims = [facts_text_by_id.get(fid, str(fid)) for fid in spec.selected_fact_ids]
    durations = _shot_durations_for_target(target_duration_seconds)

    planned: list[PlannedBatchShot] = []
    for pos, dur in enumerate(durations, start=1):
        provider_dur = resolve_provider_duration(model_id, float(dur))
        if pos == 1:
            vo_text = spec.hook.strip()
        elif fact_claims:
            vo_text = fact_claims[(pos - 2) % len(fact_claims)].strip()
        else:
            vo_text = spec.hook.strip()
        visual_prompt = (
            f"[{spec.style}] shot {pos}/{len(durations)} | {vo_text} | "
            + "，".join(fact_claims)
        )
        video_digest = compute_shared_artifact_digest(
            "video_clip",
            {
                "prompt": visual_prompt,
                "model": model_id,
                "provider": _DEFAULT_VIDEO_PROVIDER,
                "resolution": provider_res,
                "aspect_ratio": spec.aspect_ratio,
                "duration_seconds": provider_dur,
                "seed": None,
                "style": spec.style,
                "keyframe_digest": "",
                "camera_motion": "",
            },
        )
        tts_digest = compute_shared_artifact_digest(
            "tts",
            {
                "voiceover_text": vo_text,
                "voice_id": resolved_voice_id,
                "tts_speed": f"{_DEFAULT_TTS_SPEED:.2f}",
                "language": _DEFAULT_LANGUAGE,
                "tts_model": _DEFAULT_TTS_MODEL,
                "provider": _DEFAULT_TTS_PROVIDER,
            },
        )
        planned.append(
            PlannedBatchShot(
                position=pos,
                duration_seconds=dur,
                provider_duration_seconds=provider_dur,
                model_id=model_id,
                video_provider=_DEFAULT_VIDEO_PROVIDER,
                resolution=provider_res,
                tts_model=_DEFAULT_TTS_MODEL,
                tts_provider=_DEFAULT_TTS_PROVIDER,
                voice_id=resolved_voice_id,
                visual_prompt=visual_prompt,
                voiceover_text=vo_text,
                caption_text=vo_text,
                video_digest=video_digest,
                tts_digest=tts_digest,
            )
        )
    return planned


def _compute_batch_pricing(
    specs: Sequence[NormalizedVariantSpec],
    *,
    target_duration_seconds: int,
    quality_tier: str,
    voice_id: str | None,
    facts_text_by_id: Mapping[UUID, str],
) -> tuple[int, int, dict[tuple[str, str], int]]:
    """Return (dedup_credits, gross_credits, unique_artifact_cost_map) on sell-provisional-v2."""
    registry = load_sell_price_card_registry()
    version = DEFAULT_B8_SELL_PRICE_CARD_VERSION
    tier = quality_tier.strip().lower()
    if tier not in registry.get_card(version).video_credits_per_request_second:
        tier = "standard"

    gross = 0
    unique_costs: dict[tuple[str, str], int] = {}
    for spec in specs:
        shots = _variant_shot_plan(
            spec,
            target_duration_seconds=target_duration_seconds,
            quality_tier=tier,
            voice_id=voice_id,
            facts_text_by_id=facts_text_by_id,
        )
        for shot in shots:
            v_cost = registry.quote_shot_video(
                provider_duration_seconds=shot.provider_duration_seconds,
                quality_tier=tier,
                aspect_ratio=spec.aspect_ratio,
                version=version,
            ).credits
            t_cost = registry.quote_shot_tts_assembly(version=version).credits
            gross += v_cost + t_cost
            unique_costs.setdefault(("video_clip", shot.video_digest), v_cost)
            unique_costs.setdefault(("tts", shot.tts_digest), t_cost)
    dedup = sum(unique_costs.values())
    return dedup, gross, unique_costs


async def _resolve_product_confirmed_facts(
    session: AsyncSession,
    *,
    product_id: UUID,
    specs: Sequence[NormalizedVariantSpec],
) -> tuple[UUID, dict[UUID, str]]:
    """Validate snapshot exists and every variant uses ONLY confirmed/locked non-promotion facts."""
    from app.adapters.db.repositories import ProductRepository

    products = ProductRepository(session)
    snapshot = await products.get_latest_snapshot(product_id)
    if snapshot is None:
        raise VideoBatchError("BATCH_INVALID_SPEC", 422, "Product or snapshot not found.")
    all_facts = list(await products.list_facts(snapshot.id))
    facts_text_by_id = {f.id: f.claim for f in all_facts}

    for spec in specs:
        try:
            await resolve_and_validate_binding(
                session,
                scene=SceneKey.S1_PRODUCT_DIRECT,
                product_id=product_id,
                fact_snapshot_id=snapshot.id,
                selected_fact_ids=spec.selected_fact_ids,
            )
        except (ProductNotFoundError, FactSnapshotNotReady, FactSelectionInvalid) as exc:
            raise VideoBatchError("BATCH_INVALID_SPEC", 422, str(exc)) from exc
    return snapshot.id, facts_text_by_id


async def estimate_batch(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    product_id: UUID,
    target_duration_seconds: int,
    quality_tier: str = "standard",
    voice_id: str | None = None,
    variants: Sequence[Mapping[str, Any]] | None = None,
    hooks: Sequence[str] | None = None,
    fact_subsets: Sequence[Sequence[UUID | str]] | None = None,
    styles: Sequence[str] | None = None,
    aspect_ratios: Sequence[str] | None = None,
) -> dict[str, Any]:
    if target_duration_seconds not in (15, 30):
        raise VideoBatchError(
            "BATCH_INVALID_SPEC", 422, "target_duration_seconds must be 15 or 30."
        )
    specs = expand_variant_specs(
        variants=variants,
        hooks=hooks,
        fact_subsets=fact_subsets,
        styles=styles,
        aspect_ratios=aspect_ratios,
    )
    await TenantQuotaService(session, tenant_id=tenant_id).enforce_batch_variant_limit(
        len(specs)
    )
    _snap_id, facts_text = await _resolve_product_confirmed_facts(
        session, product_id=product_id, specs=specs
    )
    dedup, gross, _unique = _compute_batch_pricing(
        specs,
        target_duration_seconds=target_duration_seconds,
        quality_tier=quality_tier,
        voice_id=voice_id,
        facts_text_by_id=facts_text,
    )
    ledger_repo = PointsLedgerRepository(session, tenant_id=tenant_id)
    _bal, _hold, effective_avail, _limit = await ledger_repo.get_effective_balance_breakdown(
        default_limit=settings.local_ledger_default_available_credits
    )
    return {
        "variant_count": len(specs),
        "estimated_credits": dedup,
        "gross_credits_without_sharing": gross,
        "shared_savings_credits": max(0, gross - dedup),
        "price_card_version": DEFAULT_B8_SELL_PRICE_CARD_VERSION,
        "provisional": True,
        "available_credits": effective_avail,
        "sufficient_balance": effective_avail >= dedup,
    }


async def promote_queued_batch_variants(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    batch_id: UUID | None = None,
) -> list[UUID]:
    """Promote queued `draft` batch variants to `running` up to effective max_concurrent_projects."""
    await session.execute(
        select(func.pg_advisory_xact_lock(func.hashtext(f"studio_proj:{tenant_id}")))
    )
    eff = await TenantQuotaService(session, tenant_id=tenant_id).get_effective_quota()
    active = await TenantQuotaRepository(session, tenant_id=tenant_id).count_active_projects()
    slots = max(0, eff.max_concurrent_projects - active)
    if slots <= 0:
        return []

    base_stmt = (
        select(VideoProjectRecord)
        .join(VideoBatchRecord, VideoBatchRecord.id == VideoProjectRecord.batch_id)
        .where(
            VideoProjectRecord.tenant_id == tenant_id,
            VideoProjectRecord.batch_id.is_not(None),
            VideoProjectRecord.status == VideoProjectStatus.DRAFT.value,
            VideoProjectRecord.cancelled_at.is_(None),
            VideoProjectRecord.archived_at.is_(None),
            VideoBatchRecord.status == "running",
        )
        .with_for_update(skip_locked=True, of=VideoProjectRecord)
    )
    # Round 2 B-1: prioritize owners of unfinished shared artifacts, then deterministic
    # variant_index (stored in variant_spec), then (created_at, id).
    owns_pending_artifact = exists(
        select(BatchSharedArtifactRecord.id).where(
            BatchSharedArtifactRecord.tenant_id == tenant_id,
            BatchSharedArtifactRecord.owner_project_id == VideoProjectRecord.id,
            BatchSharedArtifactRecord.status.in_(("pending", "generating", "failed")),
        )
    )
    variant_index_expr = func.coalesce(
        cast(VideoProjectRecord.variant_spec["variant_index"].astext, Integer),
        2147483647,
    )
    if batch_id is not None:
        # Prioritize the caller's batch while still filling unused slots if needed.
        stmt = base_stmt.order_by(
            (VideoProjectRecord.batch_id != batch_id).asc(),
            owns_pending_artifact.desc(),
            variant_index_expr.asc(),
            VideoProjectRecord.created_at.asc(),
            VideoProjectRecord.id.asc(),
        )
    else:
        stmt = base_stmt.order_by(
            owns_pending_artifact.desc(),
            variant_index_expr.asc(),
            VideoProjectRecord.created_at.asc(),
            VideoProjectRecord.id.asc(),
        )
    candidates = list((await session.scalars(stmt.limit(slots))).all())
    if not candidates:
        return []

    now = datetime.now(UTC)
    outbox_repo = VideoProjectOutboxRepository(session, tenant_id=tenant_id)
    enqueued_ids: list[UUID] = []
    for proj in candidates:
        proj.status = VideoProjectStatus.RUNNING.value
        proj.updated_at = now
        await session.flush()
        shots = list(
            (
                await session.scalars(
                    select(VideoProjectShotRecord)
                    .where(
                        VideoProjectShotRecord.project_id == proj.id,
                        VideoProjectShotRecord.archived_at.is_(None),
                    )
                    .order_by(VideoProjectShotRecord.position.asc())
                )
            ).all()
        )
        for shot in shots:
            if shot.status in _ACTIVE_SHOT_STATUSES and shot.current_version_id is not None:
                ob = await outbox_repo.enqueue_shot(
                    proj.id,
                    shot_id=shot.id,
                    shot_version_id=shot.current_version_id,
                    step_key=StepKey.SEEDANCE_CLIPS.value,
                    project_revision=proj.revision,
                    task_name="app.worker.tasks.run_video_project_step",
                    queue_name=QUEUE_VIDEO_BATCH,
                    extra_payload={"batch_id": str(proj.batch_id)},
                )
                enqueued_ids.append(ob.id)
    return enqueued_ids


def _prepare_batch_variant_project(
    project: VideoProject,
    *,
    now: datetime,
) -> VideoProject:
    """Skip prior text steps and position current_step_index at assemble_final (stays DRAFT/queued)."""
    assemble_idx = len(project.steps) - 1
    seen_assemble = False
    updated_steps = []
    for idx, step in enumerate(project.steps):
        if step.key is StepKey.ASSEMBLE_FINAL:
            assemble_idx = idx
            seen_assemble = True
            updated_steps.append(
                replace(step, gate_after=None)  # Batch variants auto-complete to COMPLETED.
            )
        elif seen_assemble:
            updated_steps.append(replace(step, gate_after=None))
        else:
            updated_steps.append(
                replace(
                    step,
                    status=VideoStepStatus.SKIPPED,
                    output={"skipped": True, "reason": "batch_multishot_variant"},
                    started_at=now,
                    finished_at=now,
                )
            )
    return replace(
        project,
        status=VideoProjectStatus.DRAFT,
        steps=tuple(updated_steps),
        current_step_index=assemble_idx,
        updated_at=now,
    )


async def create_batch(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    product_id: UUID,
    title: str,
    target_duration_seconds: int,
    quality_tier: str = "standard",
    voice_id: str | None = None,
    variants: Sequence[Mapping[str, Any]] | None = None,
    hooks: Sequence[str] | None = None,
    fact_subsets: Sequence[Sequence[UUID | str]] | None = None,
    styles: Sequence[str] | None = None,
    aspect_ratios: Sequence[str] | None = None,
    auto_start: bool = True,
    actor_user_id: str | None = None,
    idempotency_key: str | None = None,
    outbox_ids_sink: list[UUID] | None = None,
) -> dict[str, Any]:
    if target_duration_seconds not in (15, 30):
        raise VideoBatchError(
            "BATCH_INVALID_SPEC", 422, "target_duration_seconds must be 15 or 30."
        )
    specs = expand_variant_specs(
        variants=variants,
        hooks=hooks,
        fact_subsets=fact_subsets,
        styles=styles,
        aspect_ratios=aspect_ratios,
    )
    quota_svc = TenantQuotaService(session, tenant_id=tenant_id)
    await quota_svc.enforce_batch_variant_limit(len(specs))
    snapshot_id, facts_text = await _resolve_product_confirmed_facts(
        session, product_id=product_id, specs=specs
    )
    resolved_voice_id = _default_batch_voice_id(voice_id)
    dedup, gross, _unique = _compute_batch_pricing(
        specs,
        target_duration_seconds=target_duration_seconds,
        quality_tier=quality_tier,
        voice_id=resolved_voice_id,
        facts_text_by_id=facts_text,
    )

    ledger_repo = PointsLedgerRepository(session, tenant_id=tenant_id)
    await ledger_repo.lock_tenant_account()
    await quota_svc.enforce_credit_quotas(
        required_credits=dedup, is_batch=True, channel="studio"
    )
    _bal, _hold, effective_avail, _limit = await ledger_repo.get_effective_balance_breakdown(
        default_limit=settings.local_ledger_default_available_credits
    )
    if effective_avail < dedup:
        raise InsufficientCreditsError(
            f"Available credits {effective_avail} insufficient for batch estimate {dedup}."
        )

    now = datetime.now(UTC)
    batch = VideoBatchRecord(
        id=uuid4(),
        tenant_id=tenant_id,
        product_id=product_id,
        fact_snapshot_id=snapshot_id,
        title=title.strip()[:200] or "批量视频任务",
        status="running" if auto_start else "pending",
        pause_reason=None,
        target_duration_seconds=target_duration_seconds,
        quality_tier=quality_tier,
        voice_id=resolved_voice_id,
        variant_count=len(specs),
        estimated_credits=dedup,
        gross_credits_without_sharing=gross,
        sell_price_card_version=DEFAULT_B8_SELL_PRICE_CARD_VERSION,
        latest_stream_event_seq=0,
        created_by_user_id=actor_user_id,
        idempotency_key=idempotency_key,
        batch_spec={
            "variant_count": len(specs),
            "quality_tier": quality_tier,
            "voice_id": resolved_voice_id,
            "auto_start": auto_start,
        },
        created_at=now,
        updated_at=now,
    )
    session.add(batch)
    await session.flush()

    p_repo = VideoProjectRepository(session, tenant_id=tenant_id)
    s_repo = VideoShotRepository(session, tenant_id=tenant_id)

    from app.adapters.db.repositories import ProductRepository
    from app.domain.video.subject_prompt import (
        build_product_subject_spec,
        resolve_locked_appearance_text,
    )

    prod_repo = ProductRepository(session)
    snapshot = await prod_repo.get_snapshot(snapshot_id)
    all_snap_facts = {f.id: f for f in await prod_repo.list_facts(snapshot_id)}
    shared_by_key: dict[tuple[str, str], BatchSharedArtifactRecord] = {}
    for variant_idx, spec in enumerate(specs):
        width, height = resolve_output_dimensions(
            None, aspect_ratio=spec.aspect_ratio, quality_tier=quality_tier
        )
        confirmed_claims = [facts_text[fid] for fid in spec.selected_fact_ids if fid in facts_text]
        sel_facts = [
            all_snap_facts[fid] for fid in spec.selected_fact_ids if fid in all_snap_facts
        ]
        subject_spec = build_product_subject_spec(
            snapshot=snapshot,
            selected_facts=sel_facts,
            is_bound=True,
        )
        appearance_lock = (
            resolve_locked_appearance_text(subject_spec)
            if subject_spec is not None
            else None
        )
        brief: dict[str, Any] = {
            "product_name": (
                subject_spec.product_name
                if subject_spec is not None
                else (snapshot.title if snapshot is not None else title.strip()[:200] or "批量商品")
            ),
            "selling_points": confirmed_claims,
            "usage_scene": spec.style,
            "tone": spec.style,
            "hook": spec.hook,
            "aspect_ratio": spec.aspect_ratio,
            "width": width,
            "height": height,
            "quality_tier": quality_tier,
            "duration_seconds": target_duration_seconds,
            "voice_id": resolved_voice_id,
            "tts_speed": _DEFAULT_TTS_SPEED,
            "language": _DEFAULT_LANGUAGE,
            "multishot_assemble": True,
        }
        if snapshot is not None and snapshot.images:
            brief["product_images"] = list(snapshot.images)
        if appearance_lock is not None:
            brief["product_appearance_lock"] = appearance_lock
        project = VideoProject.create(
            scene=SceneKey.S1_PRODUCT_DIRECT,
            title=f"{batch.title} · {spec.label}"[:200],
            brief=brief,
            now=now,
            product_id=product_id,
            fact_snapshot_id=snapshot_id,
            fact_binding_mode=FactBindingMode.BOUND,
            selected_fact_ids=spec.selected_fact_ids,
            created_by_user_id=actor_user_id,
            target_duration_seconds=target_duration_seconds,
            sell_price_card_version=DEFAULT_B8_SELL_PRICE_CARD_VERSION,
            batch_id=batch.id,
            variant_label=spec.label,
            variant_spec={
                "variant_index": variant_idx,
                "hook": spec.hook,
                "style": spec.style,
                "aspect_ratio": spec.aspect_ratio,
                "selected_fact_ids": [str(fid) for fid in spec.selected_fact_ids],
            },
        )
        # Item #6: variants start queued in `draft`; promoted respecting max_concurrent_projects.
        project = _prepare_batch_variant_project(project, now=now)
        await p_repo.add(project)

        shot_plans = _variant_shot_plan(
            spec,
            target_duration_seconds=target_duration_seconds,
            quality_tier=quality_tier,
            voice_id=resolved_voice_id,
            facts_text_by_id=facts_text,
        )
        for sp in shot_plans:
            shot_id = uuid4()
            ver_id = uuid4()

            await s_repo.add_shot(
                VideoShot(
                    id=shot_id,
                    project_id=project.id,
                    position=sp.position,
                    visual_prompt=sp.visual_prompt,
                    voiceover_text=sp.voiceover_text,
                    caption_text=sp.caption_text,
                    duration_seconds=sp.duration_seconds,
                    transition_type=TransitionType.NONE,
                    transition_duration_seconds=0.0,
                    bound_fact_ids=spec.selected_fact_ids,
                    status=ShotStatus.PENDING,
                    current_version_id=None,
                    current_version_number=1,
                    invalidated_downstream=False,
                    created_at=now,
                    updated_at=now,
                )
            )

            # Register/attach shared video_clip artifact (single owner).
            v_key = ("video_clip", sp.video_digest)
            v_shared = shared_by_key.get(v_key)
            is_v_consumer = False
            is_v_owner = False
            if v_shared is None:
                is_v_owner = True
                v_shared = BatchSharedArtifactRecord(
                    id=uuid4(),
                    tenant_id=tenant_id,
                    batch_id=batch.id,
                    artifact_kind="video_clip",
                    input_digest=sp.video_digest,
                    owner_project_id=project.id,
                    owner_shot_id=shot_id,
                    owner_shot_version_id=None,
                    status="pending",
                    credits_charged=0,
                    shared_across_count=1,
                    consumer_project_ids=[],
                    created_at=now,
                    updated_at=now,
                )
                session.add(v_shared)
                shared_by_key[v_key] = v_shared
            else:
                is_v_consumer = True
                # Round 2 I-2: never add the owner project to its own consumer_project_ids.
                if project.id != v_shared.owner_project_id:
                    consumers = list(v_shared.consumer_project_ids or [])
                    if str(project.id) not in consumers:
                        consumers.append(str(project.id))
                        v_shared.consumer_project_ids = consumers
                        v_shared.shared_across_count = 1 + len(consumers)
                        v_shared.updated_at = now

            # Register/attach shared tts artifact (single owner).
            t_key = ("tts", sp.tts_digest)
            t_shared = shared_by_key.get(t_key)
            is_t_owner = False
            if t_shared is None:
                is_t_owner = True
                t_shared = BatchSharedArtifactRecord(
                    id=uuid4(),
                    tenant_id=tenant_id,
                    batch_id=batch.id,
                    artifact_kind="tts",
                    input_digest=sp.tts_digest,
                    owner_project_id=project.id,
                    owner_shot_id=shot_id,
                    owner_shot_version_id=None,
                    status="pending",
                    credits_charged=0,
                    shared_across_count=1,
                    consumer_project_ids=[],
                    created_at=now,
                    updated_at=now,
                )
                session.add(t_shared)
                shared_by_key[t_key] = t_shared
            else:
                # Round 2 I-2: never add the owner project to its own consumer_project_ids.
                if project.id != t_shared.owner_project_id:
                    consumers = list(t_shared.consumer_project_ids or [])
                    if str(project.id) not in consumers:
                        consumers.append(str(project.id))
                        t_shared.consumer_project_ids = consumers
                        t_shared.shared_across_count = 1 + len(consumers)
                        t_shared.updated_at = now

            await session.flush()
            await s_repo.create_shot_version(
                VideoShotVersion(
                    id=ver_id,
                    shot_id=shot_id,
                    project_id=project.id,
                    version_number=1,
                    status=ShotStatus.PENDING,
                    prompt_snapshot=sp.visual_prompt,
                    voiceover_snapshot=sp.voiceover_text,
                    caption_snapshot=sp.caption_text,
                    duration_seconds=sp.duration_seconds,
                    requested_provider_duration_seconds=sp.provider_duration_seconds,
                    bound_fact_ids_snapshot=spec.selected_fact_ids,
                    model=sp.model_id,
                    resolution=sp.resolution,
                    aspect_ratio=spec.aspect_ratio,
                    seed=None,
                    consistency_mode="text_only",
                    degraded_fields=(),
                    input_digest=sp.video_digest,
                    idempotency_key=f"batch:{batch.id}:{project.id}:s{sp.position}:v1",
                    keyframe_storage_path=None,
                    keyframe_sha256=None,
                    clip_storage_path=None,
                    clip_sha256=None,
                    clip_duration_seconds=None,
                    tts_storage_path=None,
                    tts_sha256=None,
                    tts_duration_seconds=None,
                    credits_reserved=0,
                    credits_settled=0,
                    credits_released=0,
                    error_code=None,
                    error_detail=None,
                    regenerate_reason=None,
                    created_at=now,
                    updated_at=now,
                    shared_artifact_id=v_shared.id,
                    is_shared_consumer=is_v_consumer,
                )
            )
            await s_repo.update_shot(
                project.id, shot_id, values={"current_version_id": ver_id}
            )
            if is_v_owner:
                v_shared.owner_shot_version_id = ver_id
            if is_t_owner:
                t_shared.owner_shot_version_id = ver_id
            await session.flush()

    if auto_start:
        promoted_ids = await promote_queued_batch_variants(
            session, tenant_id=tenant_id, batch_id=batch.id
        )
        if outbox_ids_sink is not None:
            outbox_ids_sink.extend(promoted_ids)

    await _append_batch_event(
        session,
        batch=batch,
        event_type="batch.created",
        payload={
            "batch_id": str(batch.id),
            "status": batch.status,
            "variant_count": batch.variant_count,
            "estimated_credits": batch.estimated_credits,
            "shared_artifact_count": len(shared_by_key),
        },
        now=now,
    )
    return await get_batch_detail(session, tenant_id=tenant_id, batch_id=batch.id)


async def find_batch_shared_artifact(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    batch_id: UUID,
    artifact_kind: str,
    input_digest: str,
) -> BatchSharedArtifactRecord | None:
    return await session.scalar(
        select(BatchSharedArtifactRecord).where(
            BatchSharedArtifactRecord.tenant_id == tenant_id,
            BatchSharedArtifactRecord.batch_id == batch_id,
            BatchSharedArtifactRecord.artifact_kind == artifact_kind,
            BatchSharedArtifactRecord.input_digest == input_digest,
        )
    )


async def _has_accepted_or_unreconciled_attempt(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    project_id: UUID,
    shot_version_id: UUID | None,
    artifact_kind: str,
    treat_failed_without_active_hold_as_terminal: bool = False,
) -> bool:
    """Return True if the owner shot version has an in-flight or unknown provider task.

    Round 2 I-3: when `treat_failed_without_active_hold_as_terminal=True` and the owner shot
    version is already FAILED with NO `unreconciled` attempt and NO active ledger reserve,
    the accepted provider task is deterministically failed and handoff IS allowed.
    """
    if shot_version_id is None:
        return False
    if artifact_kind == "video_clip":
        step_key, operation = StepKey.SEEDANCE_CLIPS.value, "video"
    elif artifact_kind == "tts":
        step_key, operation = StepKey.TTS_AUDIO.value, "tts"
    else:
        return False
    submit_repo = VideoProjectSubmitRepository(session, tenant_id=tenant_id)
    open_attempts = await submit_repo.list_open_unsettled_attempts_for_shot_version(
        project_id, shot_version_id
    )
    has_unreconciled = any(
        att.operation == operation and att.status == "unreconciled"
        for att in open_attempts
    )
    if has_unreconciled:
        return True
    has_accepted_or_attached = any(
        att.operation == operation
        and att.status in ("accepted", "reconciled_attached")
        for att in open_attempts
    )
    if not has_accepted_or_attached:
        accepted = await submit_repo.find_accepted_attempt(
            project_id,
            step_key,
            operation,
            shot_version_id=shot_version_id,
        )
        has_accepted_or_attached = accepted is not None
    if not has_accepted_or_attached:
        return False
    if treat_failed_without_active_hold_as_terminal:
        owner_ver = await session.scalar(
            select(VideoProjectShotVersionRecord).where(
                VideoProjectShotVersionRecord.id == shot_version_id
            )
        )
        if owner_ver is not None and owner_ver.status == ShotStatus.FAILED.value:
            active_cr, _settled_cr, _released_cr = await PointsLedgerRepository(
                session, tenant_id=tenant_id
            ).get_shot_version_credit_totals(project_id, shot_version_id)
            if active_cr == 0:
                return False
    return True


async def _find_consumer_shot_for_artifact(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    record: BatchSharedArtifactRecord,
    candidate_project_id: UUID,
    owner_voiceover: str | None = None,
) -> tuple[UUID, UUID] | None:
    """Locate (shot_id, shot_version_id) of a pending consumer shot for handoff."""
    if record.artifact_kind == "video_clip":
        ver = await session.scalar(
            select(VideoProjectShotVersionRecord)
            .where(
                VideoProjectShotVersionRecord.project_id == candidate_project_id,
                VideoProjectShotVersionRecord.shared_artifact_id == record.id,
                VideoProjectShotVersionRecord.status.in_(("pending", "generating")),
            )
            .order_by(VideoProjectShotVersionRecord.created_at.asc())
            .limit(1)
        )
        return (ver.shot_id, ver.id) if ver is not None else None

    if record.artifact_kind == "tts":
        stmt = (
            select(VideoProjectShotVersionRecord)
            .where(
                VideoProjectShotVersionRecord.project_id == candidate_project_id,
                VideoProjectShotVersionRecord.status.in_(("pending", "generating")),
                VideoProjectShotVersionRecord.tts_storage_path.is_(None),
            )
            .order_by(VideoProjectShotVersionRecord.created_at.asc())
        )
        if owner_voiceover is not None:
            stmt = stmt.where(
                VideoProjectShotVersionRecord.voiceover_snapshot == owner_voiceover
            )
        ver = await session.scalar(stmt.limit(1))
        return (ver.shot_id, ver.id) if ver is not None else None

    return None


async def acquire_or_reuse_shared_artifact(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    shared_artifact_id: UUID,
    project_id: UUID,
    shot_id: UUID,
    shot_version_id: UUID,
    wait_timeout_seconds: int | None = None,
) -> SharedArtifactDecision:
    """Lock shared artifact row and decide reuse vs generate vs wait vs owner handoff.

    Round 2 & 3 fixes:
    - B-1: If the current owner project is still DRAFT (unstarted, cannot have accepted tasks),
      immediately hand off ownership to the calling RUNNING shot and demote old owner to consumer.
    - I-2: Exact shot-level owner check (`owner_project_id == project_id AND owner_shot_id == shot_id`)
      so duplicate-voiceover sibling shots within the same variant wait & reuse (charged once).
    - I-3 / R3-3: Use configurable `settings.shared_artifact_wait_timeout_seconds`. Allow the
      owner to resume & complete even after status transitioned to `reconciling` (keeping
      `status='reconciling'` until `complete_shared_artifact`), while non-owners still receive
      `owner_timed_out=True`.
    """
    effective_timeout = (
        settings.shared_artifact_wait_timeout_seconds
        if wait_timeout_seconds is None
        else wait_timeout_seconds
    )
    record = await session.scalar(
        select(BatchSharedArtifactRecord)
        .where(
            BatchSharedArtifactRecord.id == shared_artifact_id,
            BatchSharedArtifactRecord.tenant_id == tenant_id,
        )
        .with_for_update()
    )
    if record is None:
        raise LookupError(f"Shared artifact {shared_artifact_id} not found.")

    if record.status == "succeeded" and record.storage_path:
        METRICS_REGISTRY.inc_batch_shared_artifact_reused(
            artifact_kind=record.artifact_kind
        )
        return SharedArtifactDecision(
            artifact_id=record.id,
            artifact_kind=record.artifact_kind,
            status="succeeded",
            reused=True,
            should_generate=False,
            wait_for_owner=False,
            storage_path=record.storage_path,
            sha256=record.sha256,
            duration_seconds=record.duration_seconds,
        )

    now = datetime.now(UTC)
    # Round 2 I-2 & Round 3 R3-3: exact shot-level owner check runs BEFORE the `reconciling`
    # short-circuit so a late-completing owner can finish and record the artifact once.
    is_owner = record.owner_project_id == project_id and (
        record.owner_shot_id == shot_id or record.owner_shot_id is None
    )
    if is_owner:
        if record.status != "reconciling":
            record.status = "generating"
            record.updated_at = now
        record.owner_shot_id = shot_id
        record.owner_shot_version_id = shot_version_id
        await session.flush()
        return SharedArtifactDecision(
            artifact_id=record.id,
            artifact_kind=record.artifact_kind,
            status=record.status,
            reused=False,
            should_generate=True,
            wait_for_owner=False,
        )

    if record.status == "reconciling":
        return SharedArtifactDecision(
            artifact_id=record.id,
            artifact_kind=record.artifact_kind,
            status="reconciling",
            reused=False,
            should_generate=False,
            wait_for_owner=False,
            owner_timed_out=True,
        )

    owner_proj = await session.scalar(
        select(VideoProjectRecord).where(
            VideoProjectRecord.id == record.owner_project_id,
            VideoProjectRecord.tenant_id == tenant_id,
        )
    )
    owner_ver = (
        await session.scalar(
            select(VideoProjectShotVersionRecord).where(
                VideoProjectShotVersionRecord.id == record.owner_shot_version_id
            )
        )
        if record.owner_shot_version_id is not None
        else None
    )

    # Round 2 B-1: DRAFT owner has never started -> immediately hand off to running requester
    # and demote old DRAFT owner to consumer (prevents permanent deadlock when consumer promotes first).
    if (
        owner_proj is not None
        and owner_proj.status == VideoProjectStatus.DRAFT.value
        and owner_proj.id != project_id
        and record.status in ("pending", "generating")
    ):
        prev_owner = record.owner_project_id
        prev_owner_ver_id = record.owner_shot_version_id
        consumers = [cid for cid in (record.consumer_project_ids or []) if cid != str(project_id)]
        if str(prev_owner) not in consumers:
            consumers.append(str(prev_owner))
        record.owner_project_id = project_id
        record.owner_shot_id = shot_id
        record.owner_shot_version_id = shot_version_id
        record.consumer_project_ids = consumers
        record.shared_across_count = 1 + len(consumers)
        record.status = "generating"
        record.updated_at = now
        if record.artifact_kind == "video_clip":
            if prev_owner_ver_id is not None:
                await session.execute(
                    update(VideoProjectShotVersionRecord)
                    .where(VideoProjectShotVersionRecord.id == prev_owner_ver_id)
                    .values(is_shared_consumer=True, updated_at=now)
                )
            await session.execute(
                update(VideoProjectShotVersionRecord)
                .where(VideoProjectShotVersionRecord.id == shot_version_id)
                .values(is_shared_consumer=False, updated_at=now)
            )
        await session.flush()
        return SharedArtifactDecision(
            artifact_id=record.id,
            artifact_kind=record.artifact_kind,
            status="generating",
            reused=False,
            should_generate=True,
            wait_for_owner=False,
            handed_off_from=prev_owner,
        )

    owner_dead = (
        owner_proj is None
        or owner_proj.cancelled_at is not None
        or owner_proj.status == VideoProjectStatus.FAILED.value
        or record.status in ("failed", "cancelled")
        or (owner_ver is not None and owner_ver.status in ("failed", "cancelled"))
    )
    if owner_dead and record.status in ("pending", "generating", "failed", "cancelled"):
        # Item #9 + Round 2 I-3: block handoff ONLY if provider task is still in-flight/unknown.
        if await _has_accepted_or_unreconciled_attempt(
            session,
            tenant_id=tenant_id,
            project_id=record.owner_project_id,
            shot_version_id=record.owner_shot_version_id,
            artifact_kind=record.artifact_kind,
            treat_failed_without_active_hold_as_terminal=True,
        ):
            age_seconds = (now - record.updated_at).total_seconds()
            if age_seconds >= effective_timeout:
                record.status = "reconciling"
                record.updated_at = now
                await session.flush()
                return SharedArtifactDecision(
                    artifact_id=record.id,
                    artifact_kind=record.artifact_kind,
                    status="reconciling",
                    reused=False,
                    should_generate=False,
                    wait_for_owner=False,
                    owner_timed_out=True,
                )
            return SharedArtifactDecision(
                artifact_id=record.id,
                artifact_kind=record.artifact_kind,
                status=record.status,
                reused=False,
                should_generate=False,
                wait_for_owner=True,
            )
        prev_owner = record.owner_project_id
        consumers = [cid for cid in (record.consumer_project_ids or []) if cid != str(project_id)]
        record.owner_project_id = project_id
        record.owner_shot_id = shot_id
        record.owner_shot_version_id = shot_version_id
        record.consumer_project_ids = consumers
        record.shared_across_count = 1 + len(consumers)
        record.status = "generating"
        record.updated_at = now
        if record.artifact_kind == "video_clip":
            await session.execute(
                update(VideoProjectShotVersionRecord)
                .where(VideoProjectShotVersionRecord.id == shot_version_id)
                .values(is_shared_consumer=False, updated_at=now)
            )
        await session.flush()
        return SharedArtifactDecision(
            artifact_id=record.id,
            artifact_kind=record.artifact_kind,
            status="generating",
            reused=False,
            should_generate=True,
            wait_for_owner=False,
            handed_off_from=prev_owner,
        )

    return SharedArtifactDecision(
        artifact_id=record.id,
        artifact_kind=record.artifact_kind,
        status=record.status,
        reused=False,
        should_generate=False,
        wait_for_owner=True,
    )


async def complete_shared_artifact(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    shared_artifact_id: UUID,
    storage_path: str,
    sha256: str | None,
    duration_seconds: float | None,
    credits_charged: int,
    reservation_id: UUID | None = None,
) -> BatchSharedArtifactRecord:
    """Mark shared artifact succeeded and re-enqueue all waiting consumer shots (Item #4)."""
    record = await session.scalar(
        select(BatchSharedArtifactRecord)
        .where(
            BatchSharedArtifactRecord.id == shared_artifact_id,
            BatchSharedArtifactRecord.tenant_id == tenant_id,
        )
        .with_for_update()
    )
    if record is None:
        raise LookupError(f"Shared artifact {shared_artifact_id} not found.")
    # Round 3 R3-3: idempotent completion — never overwrite an already succeeded artifact.
    if record.status == "succeeded" and record.storage_path:
        return record
    now = datetime.now(UTC)
    record.status = "succeeded"
    record.storage_path = storage_path
    record.sha256 = sha256
    record.duration_seconds = duration_seconds
    record.credits_charged = max(0, int(credits_charged))
    record.reservation_id = reservation_id
    record.updated_at = now
    await session.flush()

    batch = await session.scalar(
        select(VideoBatchRecord).where(
            VideoBatchRecord.id == record.batch_id,
            VideoBatchRecord.tenant_id == tenant_id,
        )
    )
    if batch is None or batch.status != "running":
        return record

    consumer_uuids: list[UUID] = []
    for raw_cid in record.consumer_project_ids or []:
        try:
            consumer_uuids.append(UUID(str(raw_cid)))
        except ValueError:
            continue
    # Round 2 I-2: also wake waiting sibling shots inside the owner project itself!
    target_project_ids = set(consumer_uuids)
    target_project_ids.add(record.owner_project_id)

    owner_vo: str | None = None
    if record.artifact_kind == "tts" and record.owner_shot_version_id is not None:
        owner_vo = await session.scalar(
            select(VideoProjectShotVersionRecord.voiceover_snapshot).where(
                VideoProjectShotVersionRecord.id == record.owner_shot_version_id
            )
        )

    stmt = (
        select(VideoProjectShotVersionRecord, VideoProjectRecord)
        .join(
            VideoProjectRecord,
            VideoProjectRecord.id == VideoProjectShotVersionRecord.project_id,
        )
        .where(
            VideoProjectRecord.tenant_id == tenant_id,
            VideoProjectRecord.id.in_(list(target_project_ids)),
            VideoProjectRecord.status == VideoProjectStatus.RUNNING.value,
            VideoProjectRecord.cancelled_at.is_(None),
            VideoProjectShotVersionRecord.status == ShotStatus.PENDING.value,
        )
    )
    if record.owner_shot_version_id is not None:
        stmt = stmt.where(
            VideoProjectShotVersionRecord.id != record.owner_shot_version_id
        )
    if record.artifact_kind == "video_clip":
        stmt = stmt.where(VideoProjectShotVersionRecord.shared_artifact_id == record.id)
    elif record.artifact_kind == "tts":
        stmt = stmt.where(VideoProjectShotVersionRecord.tts_storage_path.is_(None))
        if owner_vo is not None:
            stmt = stmt.where(
                VideoProjectShotVersionRecord.voiceover_snapshot == owner_vo
            )

    waiting_rows = list((await session.execute(stmt)).all())
    outbox_repo = VideoProjectOutboxRepository(session, tenant_id=tenant_id)
    for ver, proj in waiting_rows:
        await outbox_repo.enqueue_shot(
            proj.id,
            shot_id=ver.shot_id,
            shot_version_id=ver.id,
            step_key=StepKey.SEEDANCE_CLIPS.value,
            project_revision=proj.revision,
            task_name="app.worker.tasks.run_video_project_step",
            queue_name=QUEUE_VIDEO_BATCH,
            extra_payload={"batch_id": str(record.batch_id), "shared_artifact_ready": str(record.id)},
        )
    return record


async def fail_and_handoff_shared_artifact(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    shared_artifact_id: UUID,
    failed_project_id: UUID,
    failed_shot_version_id: UUID | None = None,
) -> UUID | None:
    """Mark artifact failed when owner shot fails pre-accept and hand off to a consumer (Item #4)."""
    record = await session.scalar(
        select(BatchSharedArtifactRecord)
        .where(
            BatchSharedArtifactRecord.id == shared_artifact_id,
            BatchSharedArtifactRecord.tenant_id == tenant_id,
        )
        .with_for_update()
    )
    if record is None or record.status == "succeeded":
        return None
    if record.owner_project_id != failed_project_id:
        return None
    target_sv_id = failed_shot_version_id or record.owner_shot_version_id
    if await _has_accepted_or_unreconciled_attempt(
        session,
        tenant_id=tenant_id,
        project_id=failed_project_id,
        shot_version_id=target_sv_id,
        artifact_kind=record.artifact_kind,
        treat_failed_without_active_hold_as_terminal=True,
    ):
        # Never hand off if the provider task is genuinely in-flight or unknown.
        return None

    now = datetime.now(UTC)
    owner_vo: str | None = None
    if record.artifact_kind == "tts" and target_sv_id is not None:
        owner_vo = await session.scalar(
            select(VideoProjectShotVersionRecord.voiceover_snapshot).where(
                VideoProjectShotVersionRecord.id == target_sv_id
            )
        )

    record.status = "failed"
    record.updated_at = now

    new_owner: UUID | None = None
    new_owner_proj: VideoProjectRecord | None = None
    new_owner_shot_pair: tuple[UUID, UUID] | None = None
    remaining_consumers: list[str] = []
    for raw_cid in record.consumer_project_ids or []:
        try:
            cid = UUID(str(raw_cid))
        except ValueError:
            continue
        if new_owner is None:
            c_proj = await session.scalar(
                select(VideoProjectRecord).where(
                    VideoProjectRecord.id == cid,
                    VideoProjectRecord.tenant_id == tenant_id,
                )
            )
            if (
                c_proj is not None
                and c_proj.cancelled_at is None
                and c_proj.status != VideoProjectStatus.FAILED.value
            ):
                shot_pair = await _find_consumer_shot_for_artifact(
                    session,
                    tenant_id=tenant_id,
                    record=record,
                    candidate_project_id=cid,
                    owner_voiceover=owner_vo,
                )
                if shot_pair is not None:
                    new_owner = cid
                    new_owner_proj = c_proj
                    new_owner_shot_pair = shot_pair
                    continue
        remaining_consumers.append(str(cid))

    if new_owner is not None and new_owner_proj is not None and new_owner_shot_pair is not None:
        new_shot_id, new_ver_id = new_owner_shot_pair
        record.owner_project_id = new_owner
        record.owner_shot_id = new_shot_id
        record.owner_shot_version_id = new_ver_id
        record.consumer_project_ids = remaining_consumers
        record.status = "pending"
        record.updated_at = now
        if record.artifact_kind == "video_clip":
            await session.execute(
                update(VideoProjectShotVersionRecord)
                .where(VideoProjectShotVersionRecord.id == new_ver_id)
                .values(is_shared_consumer=False, updated_at=now)
            )
        await session.flush()
        if new_owner_proj.status == VideoProjectStatus.RUNNING.value:
            await VideoProjectOutboxRepository(session, tenant_id=tenant_id).enqueue_shot(
                new_owner,
                shot_id=new_shot_id,
                shot_version_id=new_ver_id,
                step_key=StepKey.SEEDANCE_CLIPS.value,
                project_revision=new_owner_proj.revision,
                task_name="app.worker.tasks.run_video_project_step",
                queue_name=QUEUE_VIDEO_BATCH,
                extra_payload={"batch_id": str(record.batch_id), "handoff_from": str(failed_project_id)},
            )
        return new_owner

    await session.flush()
    return None


async def handoff_or_cancel_owned_shared_artifacts(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    cancelled_project_id: UUID,
) -> list[tuple[UUID, UUID | None]]:
    """Handle shared artifacts owned by a cancelled variant.

    - Already `succeeded` artifacts are NEVER refunded or cancelled (Consumers keep reusing).
    - Artifacts whose owner has an accepted/unreconciled provider task are NOT handed off
      (avoid duplicate billing; Consumers reuse the result when it finishes/reconciles).
    - Pending/unsubmitted artifacts transfer ownership to the first eligible Consumer and
      re-enqueue the new owner's shot if its project is already running.
    """
    rows = (
        await session.scalars(
            select(BatchSharedArtifactRecord)
            .where(
                BatchSharedArtifactRecord.tenant_id == tenant_id,
                BatchSharedArtifactRecord.owner_project_id == cancelled_project_id,
            )
            .with_for_update()
        )
    ).all()
    results: list[tuple[UUID, UUID | None]] = []
    now = datetime.now(UTC)
    outbox_repo = VideoProjectOutboxRepository(session, tenant_id=tenant_id)
    for rec in rows:
        if rec.status == "succeeded":
            continue
        # Item #9: accepted/unreconciled provider task MUST NOT be handed off.
        if await _has_accepted_or_unreconciled_attempt(
            session,
            tenant_id=tenant_id,
            project_id=cancelled_project_id,
            shot_version_id=rec.owner_shot_version_id,
            artifact_kind=rec.artifact_kind,
        ):
            continue

        owner_vo: str | None = None
        if rec.artifact_kind == "tts" and rec.owner_shot_version_id is not None:
            owner_vo = await session.scalar(
                select(VideoProjectShotVersionRecord.voiceover_snapshot).where(
                    VideoProjectShotVersionRecord.id == rec.owner_shot_version_id
                )
            )

        new_owner: UUID | None = None
        new_owner_proj: VideoProjectRecord | None = None
        new_owner_shot_pair: tuple[UUID, UUID] | None = None
        remaining_consumers: list[str] = []
        for raw_cid in rec.consumer_project_ids or []:
            try:
                cid = UUID(str(raw_cid))
            except ValueError:
                continue
            if new_owner is None:
                c_proj = await session.scalar(
                    select(VideoProjectRecord).where(
                        VideoProjectRecord.id == cid,
                        VideoProjectRecord.tenant_id == tenant_id,
                    )
                )
                if (
                    c_proj is not None
                    and c_proj.cancelled_at is None
                    and c_proj.status != VideoProjectStatus.FAILED.value
                ):
                    shot_pair = await _find_consumer_shot_for_artifact(
                        session,
                        tenant_id=tenant_id,
                        record=rec,
                        candidate_project_id=cid,
                        owner_voiceover=owner_vo,
                    )
                    if shot_pair is not None:
                        new_owner = cid
                        new_owner_proj = c_proj
                        new_owner_shot_pair = shot_pair
                        continue
            remaining_consumers.append(str(cid))
        if new_owner is not None and new_owner_proj is not None and new_owner_shot_pair is not None:
            new_shot_id, new_ver_id = new_owner_shot_pair
            rec.owner_project_id = new_owner
            rec.owner_shot_id = new_shot_id
            rec.owner_shot_version_id = new_ver_id
            rec.consumer_project_ids = remaining_consumers
            rec.status = "pending"
            rec.updated_at = now
            if rec.artifact_kind == "video_clip":
                await session.execute(
                    update(VideoProjectShotVersionRecord)
                    .where(VideoProjectShotVersionRecord.id == new_ver_id)
                    .values(is_shared_consumer=False, updated_at=now)
                )
            if new_owner_proj.status == VideoProjectStatus.RUNNING.value:
                await outbox_repo.enqueue_shot(
                    new_owner,
                    shot_id=new_shot_id,
                    shot_version_id=new_ver_id,
                    step_key=StepKey.SEEDANCE_CLIPS.value,
                    project_revision=new_owner_proj.revision,
                    task_name="app.worker.tasks.run_video_project_step",
                    queue_name=QUEUE_VIDEO_BATCH,
                    extra_payload={"batch_id": str(rec.batch_id), "handoff_from": str(cancelled_project_id)},
                )
        else:
            rec.status = "cancelled"
            rec.updated_at = now
        results.append((rec.id, new_owner))
    await session.flush()
    return results


async def pause_batch_insufficient_credits(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    batch_id: UUID,
    reason: str = "INSUFFICIENT_CREDITS",
) -> VideoBatchRecord | None:
    batch = await session.scalar(
        select(VideoBatchRecord)
        .where(VideoBatchRecord.id == batch_id, VideoBatchRecord.tenant_id == tenant_id)
        .with_for_update()
    )
    if batch is None or batch.status in _TERMINAL_BATCH_STATUSES:
        return batch
    if batch.status == "paused_insufficient_credits":
        return batch
    now = datetime.now(UTC)
    batch.status = "paused_insufficient_credits"
    batch.pause_reason = reason[:64]
    batch.updated_at = now
    await _append_batch_event(
        session,
        batch=batch,
        event_type="batch.paused",
        payload={"batch_id": str(batch.id), "reason": batch.pause_reason},
        now=now,
    )
    return batch


async def reconcile_batch_status(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    batch_id: UUID,
) -> VideoBatchRecord | None:
    """Transition a batch to terminal completed/partial_completed/failed/cancelled when all variants finish."""
    batch = await session.scalar(
        select(VideoBatchRecord)
        .where(VideoBatchRecord.id == batch_id, VideoBatchRecord.tenant_id == tenant_id)
        .with_for_update()
    )
    if batch is None or batch.status in _TERMINAL_BATCH_STATUSES:
        return batch

    variants = list(
        (
            await session.scalars(
                select(VideoProjectRecord).where(
                    VideoProjectRecord.tenant_id == tenant_id,
                    VideoProjectRecord.batch_id == batch.id,
                )
            )
        ).all()
    )
    if not variants:
        return batch

    completed = 0
    failed = 0
    cancelled = 0
    in_progress = 0
    for proj in variants:
        if proj.cancelled_at is not None:
            cancelled += 1
        elif proj.status == VideoProjectStatus.COMPLETED.value:
            completed += 1
        elif proj.status == VideoProjectStatus.FAILED.value:
            failed += 1
        else:
            in_progress += 1

    if in_progress > 0:
        return batch

    if completed == len(variants):
        new_status = "completed"
    elif completed > 0:
        new_status = "partial_completed"
    elif failed > 0:
        new_status = "failed"
    else:
        new_status = "cancelled"

    now = datetime.now(UTC)
    batch.status = new_status
    batch.pause_reason = None
    batch.updated_at = now
    await _append_batch_event(
        session,
        batch=batch,
        event_type=f"batch.{new_status}",
        payload={
            "batch_id": str(batch.id),
            "status": new_status,
            "completed_variants": completed,
            "failed_variants": failed,
            "cancelled_variants": cancelled,
        },
        now=now,
    )
    return batch


async def resume_batch(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    batch_id: UUID,
    outbox_ids_sink: list[UUID] | None = None,
) -> dict[str, Any]:
    batch = await session.scalar(
        select(VideoBatchRecord)
        .where(VideoBatchRecord.id == batch_id, VideoBatchRecord.tenant_id == tenant_id)
        .with_for_update()
    )
    if batch is None:
        raise VideoBatchError("BATCH_NOT_FOUND", 404, "Video batch not found.")
    if batch.status != "paused_insufficient_credits":
        raise VideoBatchError(
            "BATCH_NOT_PAUSED", 409, f"Batch is in status {batch.status!r}, not paused."
        )
    ledger_repo = PointsLedgerRepository(session, tenant_id=tenant_id)
    await ledger_repo.lock_tenant_account()
    if (batch.pause_reason or "INSUFFICIENT_CREDITS") == "INSUFFICIENT_CREDITS":
        _bal, _hold, effective_avail, _limit = await ledger_repo.get_effective_balance_breakdown(
            default_limit=settings.local_ledger_default_available_credits
        )
        if effective_avail <= 0:
            raise InsufficientCreditsError(
                "Available credits are still insufficient to resume batch."
            )

    now = datetime.now(UTC)
    batch.status = "running"
    batch.pause_reason = None
    batch.updated_at = now

    variant_rows = (
        await session.scalars(
            select(VideoProjectRecord).where(
                VideoProjectRecord.tenant_id == tenant_id,
                VideoProjectRecord.batch_id == batch.id,
                VideoProjectRecord.cancelled_at.is_(None),
            )
        )
    ).all()
    outbox_repo = VideoProjectOutboxRepository(session, tenant_id=tenant_id)
    requeued = 0
    for proj in variant_rows:
        if proj.status != VideoProjectStatus.RUNNING.value:
            continue
        shots = (
            await session.scalars(
                select(VideoProjectShotRecord).where(
                    VideoProjectShotRecord.project_id == proj.id,
                    VideoProjectShotRecord.archived_at.is_(None),
                )
            )
        ).all()
        for shot in shots:
            if shot.status in _ACTIVE_SHOT_STATUSES and shot.current_version_id is not None:
                ob = await outbox_repo.enqueue_shot(
                    proj.id,
                    shot_id=shot.id,
                    shot_version_id=shot.current_version_id,
                    step_key=StepKey.SEEDANCE_CLIPS.value,
                    project_revision=proj.revision,
                    task_name="app.worker.tasks.run_video_project_step",
                    queue_name=QUEUE_VIDEO_BATCH,
                    extra_payload={"batch_id": str(batch.id)},
                )
                requeued += 1
                if outbox_ids_sink is not None:
                    outbox_ids_sink.append(ob.id)

    promoted_ids = await promote_queued_batch_variants(
        session, tenant_id=tenant_id, batch_id=batch.id
    )
    requeued += len(promoted_ids)
    if outbox_ids_sink is not None:
        outbox_ids_sink.extend(promoted_ids)

    await _append_batch_event(
        session,
        batch=batch,
        event_type="batch.resumed",
        payload={"batch_id": str(batch.id), "requeued_shots": requeued},
        now=now,
    )
    return await get_batch_detail(session, tenant_id=tenant_id, batch_id=batch.id)


async def cancel_batch(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    batch_id: UUID,
) -> dict[str, Any]:
    batch = await session.scalar(
        select(VideoBatchRecord)
        .where(VideoBatchRecord.id == batch_id, VideoBatchRecord.tenant_id == tenant_id)
        .with_for_update()
    )
    if batch is None:
        raise VideoBatchError("BATCH_NOT_FOUND", 404, "Video batch not found.")
    if batch.status in _TERMINAL_BATCH_STATUSES:
        return await get_batch_detail(session, tenant_id=tenant_id, batch_id=batch.id)

    now = datetime.now(UTC)
    batch.cancel_requested_at = batch.cancel_requested_at or now
    variant_rows = (
        await session.scalars(
            select(VideoProjectRecord)
            .where(
                VideoProjectRecord.tenant_id == tenant_id,
                VideoProjectRecord.batch_id == batch.id,
            )
            .order_by(VideoProjectRecord.id.asc())
            .with_for_update()
        )
    ).all()
    completed_count = 0
    for proj in variant_rows:
        if proj.status == VideoProjectStatus.COMPLETED.value:
            completed_count += 1
            continue
        proj.cancel_requested_at = proj.cancel_requested_at or now
        proj.cancelled_at = proj.cancelled_at or now
        proj.updated_at = now
        # Fixed lock order: video_batches -> video_projects -> video_project_shots -> video_project_shot_versions.
        await session.execute(
            update(VideoProjectShotRecord)
            .where(
                VideoProjectShotRecord.project_id == proj.id,
                VideoProjectShotRecord.status.in_(("pending", "generating")),
            )
            .values(status=ShotStatus.CANCELLED.value, updated_at=now)
        )
        await session.execute(
            update(VideoProjectShotVersionRecord)
            .where(
                VideoProjectShotVersionRecord.project_id == proj.id,
                VideoProjectShotVersionRecord.status.in_(("pending", "generating")),
            )
            .values(status=ShotStatus.CANCELLED.value, updated_at=now, finished_at=now)
        )
        await handoff_or_cancel_owned_shared_artifacts(
            session, tenant_id=tenant_id, cancelled_project_id=proj.id
        )

    batch.status = "partial_completed" if completed_count > 0 else "cancelled"
    batch.updated_at = now
    await _append_batch_event(
        session,
        batch=batch,
        event_type="batch.cancelled",
        payload={
            "batch_id": str(batch.id),
            "status": batch.status,
            "completed_variants": completed_count,
        },
        now=now,
    )
    return await get_batch_detail(session, tenant_id=tenant_id, batch_id=batch.id)


async def get_batch_detail(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    batch_id: UUID,
) -> dict[str, Any]:
    batch = await session.scalar(
        select(VideoBatchRecord).where(
            VideoBatchRecord.id == batch_id, VideoBatchRecord.tenant_id == tenant_id
        )
    )
    if batch is None:
        raise VideoBatchError("BATCH_NOT_FOUND", 404, "Video batch not found.")
    variants = (
        await session.scalars(
            select(VideoProjectRecord)
            .where(
                VideoProjectRecord.tenant_id == tenant_id,
                VideoProjectRecord.batch_id == batch.id,
            )
            .order_by(VideoProjectRecord.created_at.asc(), VideoProjectRecord.id.asc())
        )
    ).all()
    shared_rows = (
        await session.scalars(
            select(BatchSharedArtifactRecord).where(
                BatchSharedArtifactRecord.tenant_id == tenant_id,
                BatchSharedArtifactRecord.batch_id == batch.id,
            )
        )
    ).all()
    ledger = PointsLedgerService(session, tenant_id=tenant_id)
    variant_outputs: list[dict[str, Any]] = []
    settled_total = 0
    for proj in variants:
        summary = await PointsLedgerRepository(
            session, tenant_id=tenant_id
        ).get_project_summary(proj.id)
        settled_total += int(summary.credits_settled)
        brief = proj.brief if isinstance(proj.brief, dict) else {}
        blocked = await ledger.is_project_artifact_blocked(proj.id)
        v_status = "cancelled" if proj.cancelled_at is not None else proj.status
        variant_outputs.append(
            {
                "project_id": str(proj.id),
                "label": proj.variant_label or proj.title,
                "status": v_status,
                "aspect_ratio": str(brief.get("aspect_ratio") or "9:16"),
                "credits_settled": int(summary.credits_settled),
                "credits_reserved": int(summary.credits_reserved_active),
                "delivery_envelope_ready": (
                    proj.status == VideoProjectStatus.COMPLETED.value and not blocked
                ),
            }
        )
    return {
        "id": str(batch.id),
        "product_id": str(batch.product_id),
        "title": batch.title,
        "status": batch.status,
        "pause_reason": batch.pause_reason,
        "variant_count": batch.variant_count,
        "estimated_credits": batch.estimated_credits,
        "credits_settled_total": settled_total,
        "shared_artifact_count": len(shared_rows),
        "price_card_version": batch.sell_price_card_version,
        "provisional": True,
        "latest_event_sequence": int(batch.latest_stream_event_seq or 0),
        "variants": variant_outputs,
        "created_at": batch.created_at.isoformat(),
        "updated_at": batch.updated_at.isoformat(),
    }


async def list_batches(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    limit: int = 20,
    cursor: str | None = None,
) -> dict[str, Any]:
    stmt = (
        select(VideoBatchRecord)
        .where(VideoBatchRecord.tenant_id == tenant_id)
        .order_by(VideoBatchRecord.updated_at.desc(), VideoBatchRecord.id.desc())
        .limit(max(1, min(limit, 50)) + 1)
    )
    if cursor:
        try:
            parts = cursor.split("|", 1)
            cursor_dt = datetime.fromisoformat(parts[0])
            cursor_id = UUID(parts[1])
            stmt = stmt.where(
                (VideoBatchRecord.updated_at < cursor_dt)
                | (
                    (VideoBatchRecord.updated_at == cursor_dt)
                    & (VideoBatchRecord.id < cursor_id)
                )
            )
        except (ValueError, IndexError) as exc:
            raise VideoBatchError("INVALID_REQUEST", 422, "Invalid pagination cursor.") from exc
    rows = list((await session.scalars(stmt)).all())
    has_more = len(rows) > limit
    page = rows[:limit]
    items = [
        await get_batch_detail(session, tenant_id=tenant_id, batch_id=r.id) for r in page
    ]
    next_cursor = (
        f"{page[-1].updated_at.isoformat()}|{page[-1].id}" if has_more and page else None
    )
    return {
        "items": items,
        "next_cursor": next_cursor,
        "has_more": has_more,
    }


async def reconcile_queued_batch_promotions(
    session_factory: async_sessionmaker[AsyncSession],
) -> int:
    """Round 2 B-2 / Round 3 R3-1: periodically promote queued DRAFT batch variants across tenants.

    Cross-tenant candidate scan uses SYSTEM_QUERY_EXECUTION_OPTION; each tenant runs in its
    own transaction under `tenant_scope(tid)` and advisory lock so a single tenant failure
    never blocks others.
    """
    async with session_factory() as ro:
        tenant_ids = list(
            (
                await ro.scalars(
                    select(VideoProjectRecord.tenant_id)
                    .distinct()
                    .join(VideoBatchRecord, VideoBatchRecord.id == VideoProjectRecord.batch_id)
                    .where(
                        VideoProjectRecord.batch_id.is_not(None),
                        VideoProjectRecord.status == VideoProjectStatus.DRAFT.value,
                        VideoProjectRecord.cancelled_at.is_(None),
                        VideoProjectRecord.archived_at.is_(None),
                        VideoBatchRecord.status == "running",
                    )
                    .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
                )
            ).all()
        )
    promoted_total = 0
    for tid in tenant_ids:
        try:
            with tenant_scope(tid):
                async with session_factory() as rw, rw.begin():
                    enqueued = await promote_queued_batch_variants(rw, tenant_id=tid)
                    promoted_total += len(enqueued)
        except Exception:
            # Single-tenant failure must never stall other tenants' promotions.
            import logging

            logging.getLogger(__name__).exception(
                "queued batch promotion failed for tenant=%s", tid
            )
    return promoted_total


async def reconcile_timed_out_shared_artifacts(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    timeout_seconds: int | None = None,
    now: datetime | None = None,
) -> int:
    """Round 2 I-3 / Round 3 R3-1 & R3-3: time out shared artifacts stuck on unknown/in-flight owner attempts.

    Uses configurable `settings.shared_artifact_wait_timeout_seconds` by default and
    SYSTEM_QUERY_EXECUTION_OPTION for the cross-tenant candidate scan. Transitions artifact ->
    `reconciling`, fails waiting consumer shots with SHARED_ARTIFACT_OWNER_TIMEOUT (releasing
    any active holds on them), reconciles batch status, and promotes queued variants.
    """
    from app.application.points_ledger import PointsLedgerService
    from app.domain.billing.sell_price_card import DEFAULT_B8_SELL_PRICE_CARD_VERSION

    effective_timeout = (
        settings.shared_artifact_wait_timeout_seconds
        if timeout_seconds is None
        else timeout_seconds
    )
    current = now or datetime.now(UTC)
    cutoff = current - timedelta(seconds=max(1, int(effective_timeout)))
    async with session_factory() as ro:
        candidates = list(
            (
                await ro.execute(
                    select(
                        BatchSharedArtifactRecord.id,
                        BatchSharedArtifactRecord.tenant_id,
                    )
                    .where(
                        BatchSharedArtifactRecord.status.in_(("pending", "generating")),
                        BatchSharedArtifactRecord.updated_at <= cutoff,
                    )
                    .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
                )
            ).all()
        )
    recovered = 0
    for artifact_id, tid in candidates:
        with tenant_scope(tid):
            async with session_factory() as rw, rw.begin():
                rec = await rw.scalar(
                    select(BatchSharedArtifactRecord)
                    .where(
                        BatchSharedArtifactRecord.id == artifact_id,
                        BatchSharedArtifactRecord.tenant_id == tid,
                    )
                    .with_for_update()
                )
                if rec is None or rec.status not in ("pending", "generating"):
                    continue
                if rec.updated_at > cutoff:
                    continue
                if not await _has_accepted_or_unreconciled_attempt(
                    rw,
                    tenant_id=tid,
                    project_id=rec.owner_project_id,
                    shot_version_id=rec.owner_shot_version_id,
                    artifact_kind=rec.artifact_kind,
                    treat_failed_without_active_hold_as_terminal=True,
                ):
                    continue
                rec.status = "reconciling"
                rec.updated_at = current
                await rw.flush()

                consumer_uuids: list[UUID] = []
                for raw_cid in rec.consumer_project_ids or []:
                    try:
                        consumer_uuids.append(UUID(str(raw_cid)))
                    except ValueError:
                        continue
                target_pids = list({*consumer_uuids, rec.owner_project_id})
                stmt = (
                    select(VideoProjectShotVersionRecord)
                    .where(
                        VideoProjectShotVersionRecord.project_id.in_(target_pids),
                        VideoProjectShotVersionRecord.status == ShotStatus.PENDING.value,
                    )
                    .order_by(
                        VideoProjectShotVersionRecord.project_id.asc(),
                        VideoProjectShotVersionRecord.shot_id.asc(),
                        VideoProjectShotVersionRecord.id.asc(),
                    )
                )
                if rec.owner_shot_version_id is not None:
                    stmt = stmt.where(
                        VideoProjectShotVersionRecord.id != rec.owner_shot_version_id
                    )
                if rec.artifact_kind == "video_clip":
                    stmt = stmt.where(
                        VideoProjectShotVersionRecord.shared_artifact_id == rec.id
                    )
                elif rec.artifact_kind == "tts":
                    stmt = stmt.where(
                        VideoProjectShotVersionRecord.tts_storage_path.is_(None)
                    )
                waiting_vers = list((await rw.scalars(stmt)).all())
                s_repo = VideoShotRepository(rw, tenant_id=tid)
                ledger_repo = PointsLedgerRepository(rw, tenant_id=tid)
                ledger_svc = PointsLedgerService(
                    rw,
                    tenant_id=tid,
                    sell_price_card_version=DEFAULT_B8_SELL_PRICE_CARD_VERSION,
                )
                for ver in waiting_vers:
                    # Release any active consumer reservation (safe: consumer never submitted paid task).
                    entries = await ledger_repo.list_project_entries(ver.project_id)
                    active_res_ids = {
                        e.reservation_id
                        for e in entries
                        if e.entry_type == "reserve"
                        and isinstance(e.entry_metadata, dict)
                        and e.entry_metadata.get("shot_version_id") == str(ver.id)
                    }
                    terminal_res_ids = {
                        e.reservation_id
                        for e in entries
                        if e.entry_type in ("settle", "release")
                    }
                    for rid in active_res_ids - terminal_res_ids:
                        await ledger_svc.release(
                            reservation_id=rid,
                            outcome="failed",
                            reason_code="SHARED_ARTIFACT_OWNER_TIMEOUT",
                        )
                    # Fixed lock order: video_project_shots -> video_project_shot_versions.
                    cur_shot = await s_repo.get_shot(
                        ver.project_id,
                        ver.shot_id,
                        for_update=True,
                        include_archived=True,
                    )
                    await s_repo.update_shot_version(
                        ver.id,
                        values={
                            "status": ShotStatus.FAILED.value,
                            "error_code": "SHARED_ARTIFACT_OWNER_TIMEOUT",
                            "error_detail": "Owner shared artifact timed out awaiting reconciliation.",
                            "finished_at": current,
                        },
                        updated_at=current,
                    )
                    if cur_shot is not None and cur_shot.current_version_id == ver.id:
                        await s_repo.update_shot(
                            ver.project_id,
                            ver.shot_id,
                            values={"status": ShotStatus.FAILED.value},
                            updated_at=current,
                        )
                await reconcile_batch_status(rw, tenant_id=tid, batch_id=rec.batch_id)
                await promote_queued_batch_variants(rw, tenant_id=tid, batch_id=rec.batch_id)
                recovered += 1
    return recovered


async def reconcile_stalled_auto_assemblies(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    timeout_seconds: int = 600,
    now: datetime | None = None,
) -> int:
    """Round 2 M-4 / Round 3 R3-1 & R3-2: recover stalled auto-assembly steps.

    Strictly scoped to projects driven by the shot executor's auto-assembler
    (`batch_id IS NOT NULL` or `derivation_mode == 'regenerate'`) and skips any
    project currently holding an active execution lease.
    """
    current = now or datetime.now(UTC)
    cutoff = current - timedelta(seconds=max(1, int(timeout_seconds)))
    async with session_factory() as ro:
        rows = list(
            (
                await ro.execute(
                    select(
                        VideoProjectRecord.id,
                        VideoProjectRecord.tenant_id,
                        VideoProjectRecord.batch_id,
                        VideoProjectRecord.steps,
                    )
                    .where(
                        VideoProjectRecord.status == VideoProjectStatus.RUNNING.value,
                        VideoProjectRecord.cancelled_at.is_(None),
                        or_(
                            VideoProjectRecord.batch_id.is_not(None),
                            VideoProjectRecord.derivation_mode == "regenerate",
                        ),
                        or_(
                            VideoProjectRecord.execution_lease_token.is_(None),
                            VideoProjectRecord.execution_lease_expires_at.is_(None),
                            VideoProjectRecord.execution_lease_expires_at <= current,
                        ),
                    )
                    .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
                )
            ).all()
        )
    recovered = 0
    for pid, tid, batch_id, raw_steps in rows:
        stalled = False
        for st in raw_steps or []:
            if (
                isinstance(st, dict)
                and st.get("key") == StepKey.ASSEMBLE_FINAL.value
                and st.get("status") == VideoStepStatus.RUNNING.value
            ):
                started_raw = st.get("started_at")
                if isinstance(started_raw, str):
                    try:
                        started_dt = datetime.fromisoformat(started_raw)
                        if started_dt.tzinfo is None:
                            started_dt = started_dt.replace(tzinfo=UTC)
                        if started_dt <= cutoff:
                            stalled = True
                    except ValueError:
                        pass
                break
        if not stalled:
            continue
        with tenant_scope(tid):
            async with session_factory() as rw, rw.begin():
                row_rec = await rw.scalar(
                    select(VideoProjectRecord)
                    .where(
                        VideoProjectRecord.id == pid,
                        VideoProjectRecord.tenant_id == tid,
                    )
                    .with_for_update()
                )
                if row_rec is None:
                    continue
                if row_rec.batch_id is None and row_rec.derivation_mode != "regenerate":
                    continue
                if (
                    row_rec.execution_lease_token is not None
                    and row_rec.execution_lease_expires_at is not None
                    and row_rec.execution_lease_expires_at > current
                ):
                    continue
                p_repo = VideoProjectRepository(rw, tenant_id=tid)
                proj = await p_repo.get_for_update(pid)
                if proj is None or proj.status is not VideoProjectStatus.RUNNING:
                    continue
                cur_step = proj.current_step
                if (
                    cur_step is None
                    or cur_step.key is not StepKey.ASSEMBLE_FINAL
                    or cur_step.status is not VideoStepStatus.RUNNING
                ):
                    continue
                if cur_step.started_at is None:
                    continue
                cur_started = cur_step.started_at
                if cur_started.tzinfo is None:
                    cur_started = cur_started.replace(tzinfo=UTC)
                if cur_started > cutoff:
                    continue
                failed = proj.fail_current_step(
                    error_code="ASSEMBLY_LEASE_EXPIRED",
                    error_message="Auto-assembly step exceeded lease timeout and was recovered by reconciler.",
                )
                await p_repo.save(failed)
                METRICS_REGISTRY.inc_stalled_assembly_recovered(reason="lease_expired")
                eff_batch_id = row_rec.batch_id if row_rec.batch_id is not None else batch_id
                if eff_batch_id is not None:
                    await reconcile_batch_status(rw, tenant_id=tid, batch_id=eff_batch_id)
                await promote_queued_batch_variants(rw, tenant_id=tid, batch_id=eff_batch_id)
                recovered += 1
    return recovered
