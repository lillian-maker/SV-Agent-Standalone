"""Model-capability matrix, duration rounding, and safe consistency degradation."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from app.domain.video.budget import BudgetLimits
from app.domain.video.contracts import (
    VideoModelFamily,
    video_model,
    video_request_incompatibility_reason,
    video_route,
)
from app.domain.video.scenes import SceneKey
from app.domain.video.shots import (
    ShotBudgetPreflightExceededError,
    ShotDurationInvalidError,
)


class ShotExecutionClass(StrEnum):
    """Hybrid 6-class shot execution routing taxonomy (W6-Q1 v1.2 §3.2)."""

    T1_PRODUCT_HERO_I2V = "T1_PRODUCT_HERO_I2V"
    T2_HAND_INTERACTION_MID = "T2_HAND_INTERACTION_MID"
    T3_WORN_CONCEALED_LIFESTYLE = "T3_WORN_CONCEALED_LIFESTYLE"
    T4_PAIN_POINT_BROLL = "T4_PAIN_POINT_BROLL"
    T5_EMOTIONAL_PAYOFF = "T5_EMOTIONAL_PAYOFF"
    T6_STATIC_ENDCARD_PACKSHOT = "T6_STATIC_ENDCARD_PACKSHOT"


SHOT_EXECUTION_INPUT_MODE_MAP: dict[ShotExecutionClass, str] = {
    ShotExecutionClass.T1_PRODUCT_HERO_I2V: "first_frame",
    ShotExecutionClass.T2_HAND_INTERACTION_MID: "reference_images",
    ShotExecutionClass.T3_WORN_CONCEALED_LIFESTYLE: "text_only",
    ShotExecutionClass.T4_PAIN_POINT_BROLL: "text_only",
    ShotExecutionClass.T5_EMOTIONAL_PAYOFF: "text_only",
    ShotExecutionClass.T6_STATIC_ENDCARD_PACKSHOT: "local_ffmpeg",
}


def parse_shot_execution_class(raw: Any) -> ShotExecutionClass | None:
    """Parse a raw string/enum into ShotExecutionClass, returning None when absent or unrecognized."""
    if isinstance(raw, ShotExecutionClass):
        return raw
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip().upper()
    if not cleaned:
        return None
    try:
        return ShotExecutionClass(cleaned)
    except ValueError:
        return None


@dataclass(frozen=True, slots=True)
class ModelConsistencyCapabilities:
    model_id: str
    supports_first_frame: bool
    supports_last_frame: bool
    supports_reference_images: bool
    frames_and_refs_mutually_exclusive: bool
    max_reference_images: int
    supports_seed: bool
    supports_native_audio: bool
    supports_motion_control: bool


MODEL_CONSISTENCY_MATRIX: dict[str, ModelConsistencyCapabilities] = {
    "minimax-video-h3": ModelConsistencyCapabilities(
        model_id="minimax-video-h3",
        supports_first_frame=True,
        supports_last_frame=True,
        supports_reference_images=True,
        frames_and_refs_mutually_exclusive=True,
        max_reference_images=10,
        supports_seed=False,
        supports_native_audio=True,
        supports_motion_control=False,
    ),
    "kling-video-v3": ModelConsistencyCapabilities(
        model_id="kling-video-v3",
        supports_first_frame=True,
        supports_last_frame=True,
        supports_reference_images=False,
        frames_and_refs_mutually_exclusive=True,
        max_reference_images=0,
        supports_seed=False,
        supports_native_audio=True,
        supports_motion_control=False,
    ),
    "kling-video-v4": ModelConsistencyCapabilities(
        model_id="kling-video-v4",
        supports_first_frame=True,
        supports_last_frame=True,
        supports_reference_images=True,
        frames_and_refs_mutually_exclusive=False,
        max_reference_images=10,
        supports_seed=False,
        supports_native_audio=False,
        supports_motion_control=False,
    ),
    "kling-video-motion-control-v3.0": ModelConsistencyCapabilities(
        model_id="kling-video-motion-control-v3.0",
        supports_first_frame=True,
        supports_last_frame=False,
        supports_reference_images=False,
        frames_and_refs_mutually_exclusive=True,
        max_reference_images=0,
        supports_seed=False,
        supports_native_audio=False,
        supports_motion_control=True,
    ),
    "pixverse-video-c1": ModelConsistencyCapabilities(
        model_id="pixverse-video-c1",
        supports_first_frame=True,
        supports_last_frame=True,
        supports_reference_images=True,
        frames_and_refs_mutually_exclusive=True,
        max_reference_images=10,
        supports_seed=True,
        supports_native_audio=True,
        supports_motion_control=False,
    ),
}


@dataclass(frozen=True, slots=True)
class ConsistencyDecision:
    mode: str
    first_frame_url: str | None
    last_frame_url: str | None
    reference_image_urls: tuple[str, ...]
    seed: int | None
    audio: bool
    degraded_fields: tuple[str, ...]
    fallback_reason: str | None = None


def resolve_provider_duration(model_id: str, required_seconds: float) -> int:
    """Return the smallest integer duration supported by the model >= ceil(required_seconds)."""
    if required_seconds <= 0:
        raise ShotDurationInvalidError("Requested duration must be positive.")
    spec = video_model(model_id)
    target = math.ceil(required_seconds - 1e-6)
    candidates = sorted(d for d in spec.durations if d >= target)
    if not candidates:
        raise ShotDurationInvalidError(
            f"Duration {required_seconds:.2f}s (rounded to {target}s) exceeds "
            f"{model_id} maximum ({max(spec.durations)}s)."
        )
    return candidates[0]


def validate_shots_provider_duration_preflight(
    shot_durations: Sequence[int],
    *,
    scene: SceneKey,
    target_duration_seconds: int,
    base_limits: BudgetLimits | None = None,
    model_id: str | None = None,
) -> int:
    """Free preflight: reject shot layouts whose single-pass rounded duration exceeds cap."""
    resolved_model = model_id or video_route(scene).primary
    total_requested = sum(resolve_provider_duration(resolved_model, float(d)) for d in shot_durations)
    limits = BudgetLimits.for_multi_shot(
        target_duration_seconds=target_duration_seconds,
        base=base_limits,
    )
    if limits.max_video_seconds > 0 and total_requested > limits.max_video_seconds:
        raise ShotBudgetPreflightExceededError(
            f"Single-pass provider-requested duration ({total_requested}s on {resolved_model}) "
            f"exceeds fixed multi-shot cap ({limits.max_video_seconds:.0f}s for "
            f"{target_duration_seconds}s project)."
        )
    return total_requested


def resolve_shot_video_request(
    *,
    model: str,
    duration_seconds: int,
    resolution: str,
    aspect_ratio: str,
    first_frame_url: str | None = None,
    last_frame_url: str | None = None,
    reference_image_urls: Sequence[str] = (),
    product_primary_image_url: str | None = None,
    motion_video_url: str | None = None,
    seed: int | None = None,
    audio: bool = False,
    execution_class: ShotExecutionClass | str | None = None,
    seamless_extension: bool = False,
) -> ConsistencyDecision:
    """Resolve consistency parameters per model capabilities and optional ShotExecutionClass.

    Model native audio defaults to ``False`` (coordinator approval B2 item (7));
    the final video track consists solely of voiceover + background music.
    """
    resolved_class = parse_shot_execution_class(execution_class)
    if resolved_class is ShotExecutionClass.T6_STATIC_ENDCARD_PACKSHOT:
        return ConsistencyDecision(
            mode="local_ffmpeg",
            first_frame_url=None,
            last_frame_url=None,
            reference_image_urls=(),
            seed=None,
            audio=False,
            degraded_fields=(),
            fallback_reason=None,
        )

    spec = video_model(model)
    caps = MODEL_CONSISTENCY_MATRIX.get(model)
    if caps is None:
        caps = ModelConsistencyCapabilities(
            model_id=model,
            supports_first_frame=True,
            supports_last_frame=spec.family is not VideoModelFamily.KLING,
            supports_reference_images=spec.reference_images,
            frames_and_refs_mutually_exclusive=spec.family
            in {VideoModelFamily.MINIMAX, VideoModelFamily.PIXVERSE},
            max_reference_images=10 if spec.reference_images else 0,
            supports_seed=spec.family is VideoModelFamily.PIXVERSE,
            supports_native_audio=spec.native_audio,
            supports_motion_control=spec.motion_control,
        )

    degraded: list[str] = []
    fallback_reason: str | None = None
    effective_audio = False
    if audio:
        if caps.supports_native_audio:
            effective_audio = True
        else:
            degraded.append("audio")

    effective_seed = seed if (seed is not None and caps.supports_seed) else None
    if seed is not None and not caps.supports_seed:
        degraded.append("seed")

    if resolved_class in {
        ShotExecutionClass.T3_WORN_CONCEALED_LIFESTYLE,
        ShotExecutionClass.T4_PAIN_POINT_BROLL,
        ShotExecutionClass.T5_EMOTIONAL_PAYOFF,
    }:
        return ConsistencyDecision(
            mode="text_only",
            first_frame_url=None,
            last_frame_url=None,
            reference_image_urls=(),
            seed=effective_seed,
            audio=effective_audio,
            degraded_fields=tuple(dict.fromkeys(degraded)),
            fallback_reason=None,
        )

    clean_product_img = (
        product_primary_image_url.strip()
        if isinstance(product_primary_image_url, str) and product_primary_image_url.strip()
        else None
    )
    clean_refs_list = [url.strip() for url in reference_image_urls if url and url.strip()]
    eff_first_input = first_frame_url if (first_frame_url and caps.supports_first_frame) else None

    if resolved_class is ShotExecutionClass.T1_PRODUCT_HERO_I2V:
        t1_candidate = eff_first_input or clean_product_img
        if t1_candidate is not None:
            if seamless_extension and caps.supports_first_frame:
                # T1 product hero anchors the attested seamless photo as first_frame_url for minimal drift.
                eff_first_input = t1_candidate
                clean_product_img = None
                clean_refs_list = []
            else:
                # Non-seamless 9:16 extension: degrade off first_frame to reference_images or text_only.
                eff_first_input = None
                clean_product_img = None
                degraded.append("first_frame_url")
                fallback_reason = "first_frame_aspect_mismatch"
                if caps.supports_reference_images and not caps.supports_motion_control:
                    if t1_candidate not in clean_refs_list:
                        clean_refs_list.insert(0, t1_candidate)
                else:
                    clean_refs_list = []

    if clean_product_img is not None:
        if caps.supports_motion_control:
            fallback_reason = "motion_control_does_not_support_reference_images"
            degraded.append("reference_image_urls")
        elif caps.supports_reference_images:
            if caps.frames_and_refs_mutually_exclusive and (eff_first_input or last_frame_url):
                fallback_reason = "first_frame_takes_precedence_on_exclusive_model"
                degraded.append("reference_image_urls")
            else:
                if clean_product_img not in clean_refs_list:
                    clean_refs_list.insert(0, clean_product_img)
        elif caps.supports_first_frame:
            if eff_first_input is None:
                eff_first_input = clean_product_img
                fallback_reason = f"{model}_supports_first_frame_only_used_as_first_frame"
            else:
                fallback_reason = (
                    f"{model}_does_not_support_reference_images_and_first_frame_set"
                )
                degraded.append("reference_image_urls")
        else:
            fallback_reason = f"{model}_does_not_support_reference_images_or_first_frame"
            degraded.append("reference_image_urls")

    clean_refs = tuple(clean_refs_list)
    if len(clean_refs) > caps.max_reference_images and caps.max_reference_images > 0:
        clean_refs = clean_refs[: caps.max_reference_images]
        degraded.append("reference_image_urls_truncated")

    if caps.supports_motion_control or motion_video_url:
        if not caps.supports_motion_control:
            degraded.append("motion_video_url")
        else:
            if last_frame_url:
                degraded.append("last_frame_url")
            if clean_refs:
                degraded.append("reference_image_urls")
            if eff_first_input and motion_video_url:
                return ConsistencyDecision(
                    mode="motion_control",
                    first_frame_url=eff_first_input,
                    last_frame_url=None,
                    reference_image_urls=(),
                    seed=effective_seed,
                    audio=False,
                    degraded_fields=tuple(dict.fromkeys(degraded)),
                    fallback_reason=fallback_reason,
                )

    eff_first = eff_first_input
    eff_last: str | None = None
    if last_frame_url:
        if eff_first and caps.supports_last_frame:
            eff_last = last_frame_url
        else:
            degraded.append("last_frame_url")

    eff_refs: tuple[str, ...] = ()
    if clean_refs:
        if not caps.supports_reference_images:
            degraded.append("reference_image_urls")
            if fallback_reason is None:
                fallback_reason = f"{model}_does_not_support_reference_images"
        elif caps.frames_and_refs_mutually_exclusive and (eff_first or eff_last):
            # Prefer explicit frame anchoring when both are supplied on exclusive models.
            degraded.append("reference_image_urls")
            if fallback_reason is None:
                fallback_reason = "first_frame_takes_precedence_on_exclusive_model"
        else:
            eff_refs = clean_refs

    if eff_first and eff_last:
        mode = "first_last_frame"
    elif eff_first and eff_refs:
        mode = "first_frame_and_reference"
    elif eff_first:
        mode = "first_frame"
    elif eff_refs:
        mode = "reference_images"
    else:
        mode = "text_only"

    # Defensive check: confirm the resulting request is strictly valid for the adapter.
    incompatibility = video_request_incompatibility_reason(
        model=model,
        duration_seconds=duration_seconds,
        resolution=resolution,
        aspect_ratio=aspect_ratio,
        audio=effective_audio,
        first_frame_url=eff_first,
        last_frame_url=eff_last,
        reference_image_urls=eff_refs,
        motion_video_url=motion_video_url if mode == "motion_control" else None,
    )
    if incompatibility is not None and eff_refs:
        degraded.append("reference_image_urls")
        if fallback_reason is None:
            fallback_reason = incompatibility
        eff_refs = ()
        mode = "first_last_frame" if (eff_first and eff_last) else ("first_frame" if eff_first else "text_only")
    return ConsistencyDecision(
        mode=mode,
        first_frame_url=eff_first,
        last_frame_url=eff_last,
        reference_image_urls=eff_refs,
        seed=effective_seed,
        audio=effective_audio,
        degraded_fields=tuple(dict.fromkeys(degraded)),
        fallback_reason=fallback_reason,
    )
