"""Batch variant expansion, full-input shared-artifact dedup, owner handoff & pause/resume (B8).

Rules (Coordinator approval M2=A, Q2=A):
- Only confirmed/locked non-promotion product facts may be used in batch variants.
- `input_digest` covers ALL generation inputs for the artifact kind; any single difference
  prevents sharing.
- Deduplicated unique artifacts are charged ONCE at the original `sell-provisional-v2` rate
  (no discount, no surcharge). Consumer variants reuse succeeded artifacts at 0 credits.
- Owner handoff occurs ONLY before the shared artifact succeeds. Once succeeded/settled,
  cancelling the Owner does NOT refund that entry and Consumers keep reusing it.
- Owner waiver/freeze blocks every Consumer project's delivery (handled via lineage in
  `PointsLedgerService.is_project_artifact_blocked`).
- Mid-run `InsufficientCreditsError` pauses the batch (`paused_insufficient_credits`) without
  discarding completed variants; `resume_batch` resumes pending variants after top-up.
"""

from __future__ import annotations

import itertools
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.batch_quota_models import (
    BatchSharedArtifactRecord,
    VideoBatchRecord,
    VideoBatchStreamEventRecord,
)
from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.video_project_models import VideoProjectRecord
from app.adapters.db.video_project_outbox_repository import VideoProjectOutboxRepository
from app.adapters.db.video_project_repository import VideoProjectRepository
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
from app.domain.video.projects import (
    FactBindingMode,
    FactSelectionInvalid,
    FactSnapshotNotReady,
    VideoProject,
    VideoProjectStatus,
)
from app.domain.video.scenes import SceneKey
from app.domain.video.shots import (
    ShotStatus,
    TransitionType,
    VideoShot,
    VideoShotVersion,
)
from app.observability.metrics import METRICS_REGISTRY
from app.ports.points_ledger import InsufficientCreditsError
from app.settings import settings

_TERMINAL_BATCH_STATUSES = frozenset({"completed", "partial_completed", "failed", "cancelled"})
_ACTIVE_SHOT_STATUSES = frozenset({"pending", "generating"})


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
class SharedArtifactDecision:
    artifact_id: UUID
    artifact_kind: str
    status: str
    reused: bool
    should_generate: bool
    wait_for_owner: bool
    handed_off_from: UUID | None = None
    storage_path: str | None = None
    sha256: str | None = None
    duration_seconds: float | None = None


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
        canonical_payload = {
            "artifact_kind": "tts",
            "voiceover_text": str(inputs.get("voiceover_text") or "").strip(),
            "voice_id": str(inputs.get("voice_id") or "").strip(),
            "tts_speed": str(inputs.get("tts_speed", "1.0")),
            "language": str(inputs.get("language") or "zh-CN").strip(),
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


def _variant_shared_keys(
    spec: NormalizedVariantSpec,
    *,
    target_duration_seconds: int,
    quality_tier: str,
    voice_id: str | None,
    facts_text_by_id: Mapping[UUID, str],
) -> tuple[str, str, int]:
    """Compute (video_digest, tts_digest, provider_duration_seconds) for a variant's primary shot."""
    fact_claims = [facts_text_by_id.get(fid, str(fid)) for fid in spec.selected_fact_ids]
    vo_text = "；".join([spec.hook, *fact_claims])
    width, height = resolve_output_dimensions(
        None, aspect_ratio=spec.aspect_ratio, quality_tier=quality_tier
    )
    shot_dur = min(15, max(5, int(target_duration_seconds)))
    video_prompt = f"[{spec.style}] {spec.hook} | " + "，".join(fact_claims)
    video_digest = compute_shared_artifact_digest(
        "video_clip",
        {
            "prompt": video_prompt,
            "model": "seedance-default",
            "provider": "seedance",
            "resolution": f"{width}x{height}",
            "aspect_ratio": spec.aspect_ratio,
            "duration_seconds": shot_dur,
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
            "voice_id": voice_id or "default",
            "tts_speed": "1.0",
            "language": "zh-CN",
            "tts_model": "tts-default",
            "provider": "tts",
        },
    )
    return video_digest, tts_digest, shot_dur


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
        v_digest, t_digest, shot_dur = _variant_shared_keys(
            spec,
            target_duration_seconds=target_duration_seconds,
            quality_tier=tier,
            voice_id=voice_id,
            facts_text_by_id=facts_text_by_id,
        )
        v_cost = registry.quote_shot_video(
            provider_duration_seconds=shot_dur,
            quality_tier=tier,
            aspect_ratio=spec.aspect_ratio,
            version=version,
        ).credits
        t_cost = registry.quote_shot_tts_assembly(version=version).credits
        gross += v_cost + t_cost
        unique_costs.setdefault(("video_clip", v_digest), v_cost)
        unique_costs.setdefault(("tts", t_digest), t_cost)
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
    available: int | None = None
    sufficient: bool | None = None
    ledger_repo = PointsLedgerRepository(session, tenant_id=tenant_id)
    _bal, _hold, effective_avail, _limit = await ledger_repo.get_effective_balance_breakdown(
        default_limit=settings.local_ledger_default_available_credits
    )
    available = effective_avail
    sufficient = effective_avail >= dedup
    return {
        "variant_count": len(specs),
        "estimated_credits": dedup,
        "gross_credits_without_sharing": gross,
        "shared_savings_credits": max(0, gross - dedup),
        "price_card_version": DEFAULT_B8_SELL_PRICE_CARD_VERSION,
        "provisional": True,
        "available_credits": available,
        "sufficient_balance": sufficient,
    }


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
    dedup, gross, _unique = _compute_batch_pricing(
        specs,
        target_duration_seconds=target_duration_seconds,
        quality_tier=quality_tier,
        voice_id=voice_id,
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
        voice_id=voice_id,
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
            "voice_id": voice_id,
            "auto_start": auto_start,
        },
        created_at=now,
        updated_at=now,
    )
    session.add(batch)
    await session.flush()

    p_repo = VideoProjectRepository(session, tenant_id=tenant_id)
    s_repo = VideoShotRepository(session, tenant_id=tenant_id)
    outbox_repo = VideoProjectOutboxRepository(session, tenant_id=tenant_id)

    shared_by_key: dict[tuple[str, str], BatchSharedArtifactRecord] = {}
    created_projects: list[VideoProject] = []
    for spec in specs:
        width, height = resolve_output_dimensions(
            None, aspect_ratio=spec.aspect_ratio, quality_tier=quality_tier
        )
        confirmed_claims = [facts_text[fid] for fid in spec.selected_fact_ids if fid in facts_text]
        brief: dict[str, Any] = {
            "product_name": title.strip()[:200] or "批量商品",
            "selling_points": confirmed_claims,
            "usage_scene": spec.style,
            "tone": spec.style,
            "hook": spec.hook,
            "aspect_ratio": spec.aspect_ratio,
            "width": width,
            "height": height,
            "quality_tier": quality_tier,
            "duration_seconds": target_duration_seconds,
        }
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
                "hook": spec.hook,
                "style": spec.style,
                "aspect_ratio": spec.aspect_ratio,
                "selected_fact_ids": [str(fid) for fid in spec.selected_fact_ids],
            },
        )
        if auto_start:
            from dataclasses import replace

            project = replace(project, status=VideoProjectStatus.RUNNING)
        await p_repo.add(project)
        created_projects.append(project)

        v_digest, t_digest, shot_dur = _variant_shared_keys(
            spec,
            target_duration_seconds=target_duration_seconds,
            quality_tier=quality_tier,
            voice_id=voice_id,
            facts_text_by_id=facts_text,
        )
        shot_id = uuid4()
        ver_id = uuid4()

        # Acyclic FK insert order:
        # 1. video_project_shots (current_version_id=None)
        # 2. batch_shared_artifacts (owner_shot_id=shot_id, owner_shot_version_id=None)
        # 3. video_project_shot_versions (shared_artifact_id=v_shared.id)
        # 4. update video_project_shots.current_version_id & batch_shared_artifacts.owner_shot_version_id
        vo_text = "；".join([spec.hook, *confirmed_claims])
        prompt_text = f"[{spec.style}] {spec.hook} | " + "，".join(confirmed_claims)
        await s_repo.add_shot(
            VideoShot(
                id=shot_id,
                project_id=project.id,
                position=1,
                visual_prompt=prompt_text,
                voiceover_text=vo_text,
                caption_text=vo_text,
                duration_seconds=shot_dur,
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
        v_key = ("video_clip", v_digest)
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
                input_digest=v_digest,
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
            consumers = list(v_shared.consumer_project_ids or [])
            consumers.append(str(project.id))
            v_shared.consumer_project_ids = consumers
            v_shared.shared_across_count = 1 + len(consumers)
            v_shared.updated_at = now

        # Register/attach shared tts artifact (single owner).
        t_key = ("tts", t_digest)
        t_shared = shared_by_key.get(t_key)
        is_t_owner = False
        if t_shared is None:
            is_t_owner = True
            t_shared = BatchSharedArtifactRecord(
                id=uuid4(),
                tenant_id=tenant_id,
                batch_id=batch.id,
                artifact_kind="tts",
                input_digest=t_digest,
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
            consumers = list(t_shared.consumer_project_ids or [])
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
                prompt_snapshot=prompt_text,
                voiceover_snapshot=vo_text,
                caption_snapshot=vo_text,
                duration_seconds=shot_dur,
                requested_provider_duration_seconds=None,
                bound_fact_ids_snapshot=spec.selected_fact_ids,
                model="seedance-default",
                resolution=f"{width}x{height}",
                aspect_ratio=spec.aspect_ratio,
                seed=None,
                consistency_mode="text_only",
                degraded_fields=(),
                input_digest=v_digest,
                idempotency_key=f"batch:{batch.id}:{project.id}:s1:v1",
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
            await outbox_repo.enqueue_shot(
                project.id,
                shot_id=shot_id,
                shot_version_id=ver_id,
                step_key="seedance_clips",
                project_revision=project.revision,
                task_name="app.worker.tasks.run_video_project_step",
                queue_name=QUEUE_VIDEO_BATCH,
                extra_payload={"batch_id": str(batch.id)},
            )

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


async def acquire_or_reuse_shared_artifact(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    shared_artifact_id: UUID,
    project_id: UUID,
    shot_id: UUID,
    shot_version_id: UUID,
) -> SharedArtifactDecision:
    """Lock shared artifact row and decide reuse vs generate vs wait vs owner handoff."""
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
    if record.owner_project_id == project_id:
        record.status = "generating"
        record.owner_shot_id = shot_id
        record.owner_shot_version_id = shot_version_id
        record.updated_at = now
        await session.flush()
        return SharedArtifactDecision(
            artifact_id=record.id,
            artifact_kind=record.artifact_kind,
            status="generating",
            reused=False,
            should_generate=True,
            wait_for_owner=False,
        )

    # Check if the current Owner was cancelled/failed BEFORE succeeding -> hand off ownership!
    owner_proj = await session.scalar(
        select(VideoProjectRecord).where(
            VideoProjectRecord.id == record.owner_project_id,
            VideoProjectRecord.tenant_id == tenant_id,
        )
    )
    owner_dead = owner_proj is None or owner_proj.cancelled_at is not None or (
        owner_proj.status == VideoProjectStatus.FAILED.value
    )
    if owner_dead and record.status in ("pending", "generating", "failed"):
        prev_owner = record.owner_project_id
        consumers = [cid for cid in (record.consumer_project_ids or []) if cid != str(project_id)]
        record.owner_project_id = project_id
        record.owner_shot_id = shot_id
        record.owner_shot_version_id = shot_version_id
        record.consumer_project_ids = consumers
        record.status = "generating"
        record.updated_at = now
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
    record.status = "succeeded"
    record.storage_path = storage_path
    record.sha256 = sha256
    record.duration_seconds = duration_seconds
    record.credits_charged = max(0, int(credits_charged))
    record.reservation_id = reservation_id
    record.updated_at = datetime.now(UTC)
    await session.flush()
    return record


async def handoff_or_cancel_owned_shared_artifacts(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    cancelled_project_id: UUID,
) -> list[tuple[UUID, UUID | None]]:
    """Handle shared artifacts owned by a cancelled variant.

    - Already `succeeded` artifacts are NEVER refunded or cancelled (Consumers keep reusing).
    - Pending/generating artifacts transfer ownership to the first non-cancelled Consumer.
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
    for rec in rows:
        if rec.status == "succeeded":
            # Coordinator Q2: after success/settlement, Owner cancel MUST NOT refund or revoke.
            continue
        new_owner: UUID | None = None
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
                if c_proj is not None and c_proj.cancelled_at is None:
                    new_owner = cid
                    continue
            remaining_consumers.append(str(cid))
        if new_owner is not None:
            rec.owner_project_id = new_owner
            rec.owner_shot_id = None
            rec.owner_shot_version_id = None
            rec.consumer_project_ids = remaining_consumers
            rec.status = "pending"
            rec.updated_at = now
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
    batch.pause_reason = "INSUFFICIENT_CREDITS"
    batch.updated_at = now
    await _append_batch_event(
        session,
        batch=batch,
        event_type="batch.paused",
        payload={"batch_id": str(batch.id), "reason": "INSUFFICIENT_CREDITS"},
        now=now,
    )
    return batch


async def resume_batch(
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
    if batch.status != "paused_insufficient_credits":
        raise VideoBatchError(
            "BATCH_NOT_PAUSED", 409, f"Batch is in status {batch.status!r}, not paused."
        )
    ledger_repo = PointsLedgerRepository(session, tenant_id=tenant_id)
    await ledger_repo.lock_tenant_account()
    _bal, _hold, effective_avail, _limit = await ledger_repo.get_effective_balance_breakdown(
        default_limit=settings.local_ledger_default_available_credits
    )
    if effective_avail <= 0:
        raise InsufficientCreditsError("Available credits are still insufficient to resume batch.")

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
        if proj.status == VideoProjectStatus.COMPLETED.value:
            continue
        proj.status = VideoProjectStatus.RUNNING.value
        proj.updated_at = now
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
                await outbox_repo.enqueue_shot(
                    proj.id,
                    shot_id=shot.id,
                    shot_version_id=shot.current_version_id,
                    step_key="seedance_clips",
                    project_revision=proj.revision,
                    task_name="app.worker.tasks.run_video_project_step",
                    queue_name=QUEUE_VIDEO_BATCH,
                    extra_payload={"batch_id": str(batch.id)},
                )
                requeued += 1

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
        await session.execute(
            update(VideoProjectShotVersionRecord)
            .where(
                VideoProjectShotVersionRecord.project_id == proj.id,
                VideoProjectShotVersionRecord.status.in_(("pending", "generating")),
            )
            .values(status=ShotStatus.CANCELLED.value, updated_at=now, finished_at=now)
        )
        await session.execute(
            update(VideoProjectShotRecord)
            .where(
                VideoProjectShotRecord.project_id == proj.id,
                VideoProjectShotRecord.status.in_(("pending", "generating")),
            )
            .values(status=ShotStatus.CANCELLED.value, updated_at=now)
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
