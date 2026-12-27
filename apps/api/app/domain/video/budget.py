from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

DEFAULT_MAX_IMAGES = 4
DEFAULT_MAX_VIDEO_SECONDS = 30.0
DEFAULT_MAX_TTS_CHARACTERS = 2000
DEFAULT_MAX_PAID_SUBMITS = 6
DEFAULT_MAX_TEXT_CALLS = 20
DEFAULT_MAX_CREDITS = 500

# Fixed per-target-duration shot ceilings (coordinator approval B2 / Q3).
# Derived multi-shot hard caps depend ONLY on target_duration_seconds and this
# fixed table, never on the mutable current shot count.
MAX_SHOTS_BY_TARGET_DURATION: dict[int, int] = {
    15: 6,
    30: 12,
}


@dataclass(frozen=True, slots=True)
class BudgetLimits:
    max_images: int = DEFAULT_MAX_IMAGES
    max_video_seconds: float = DEFAULT_MAX_VIDEO_SECONDS
    max_tts_characters: int = DEFAULT_MAX_TTS_CHARACTERS
    max_paid_submits: int = DEFAULT_MAX_PAID_SUBMITS
    max_text_calls: int = DEFAULT_MAX_TEXT_CALLS
    max_credits: int = DEFAULT_MAX_CREDITS

    def __post_init__(self) -> None:
        if self.max_images < 0:
            raise ValueError("max_images must be non-negative")
        if self.max_video_seconds < 0:
            raise ValueError("max_video_seconds must be non-negative")
        if self.max_tts_characters < 0:
            raise ValueError("max_tts_characters must be non-negative")
        if self.max_paid_submits < 0:
            raise ValueError("max_paid_submits must be non-negative")
        if self.max_text_calls < 0:
            raise ValueError("max_text_calls must be non-negative")
        if self.max_credits < 0:
            raise ValueError("max_credits must be non-negative")

    @classmethod
    def for_multi_shot(
        cls,
        *,
        target_duration_seconds: int,
        base: "BudgetLimits | None" = None,
    ) -> "BudgetLimits":
        """Derive fixed project hard caps for a 15s or 30s multi-shot project.

        Formulas depend ONLY on persisted ``target_duration_seconds`` and
        ``MAX_SHOTS_BY_TARGET_DURATION`` (never on mutable current shot count).

        Because shots may be 1..15s while provider models enforce minimums of
        3s or 4s, extreme short-shot layouts (e.g., 6 shots on a 15s project
        with a 4s-minimum model -> worst-case 30s/pass, 60s for 2 passes) can
        exceed the derived ceiling (42s for 15s; 84s for 30s). The cap is
        intentionally tight on the safe side; call
        ``validate_shots_provider_duration_preflight`` on create/edit to block
        layouts whose single pass exceeds ``max_video_seconds`` before payment.

        Non-zero dimensions use ``max(base, derived)``, so lowering global
        operator defaults does NOT lower multi-shot hard caps. Only setting a
        base dimension strictly to ``0`` forbids that category.
        """
        if target_duration_seconds not in MAX_SHOTS_BY_TARGET_DURATION:
            raise ValueError(
                f"Unsupported multi-shot target_duration_seconds: {target_duration_seconds}. "
                f"Allowed values: {sorted(MAX_SHOTS_BY_TARGET_DURATION)}."
            )
        ref = base or cls()
        d = target_duration_seconds
        m = MAX_SHOTS_BY_TARGET_DURATION[d]
        return cls(
            max_images=0 if ref.max_images == 0 else max(ref.max_images, 2 * m),
            max_video_seconds=(
                0.0
                if ref.max_video_seconds == 0
                else max(ref.max_video_seconds, float(2 * (d + m)))
            ),
            max_tts_characters=(
                0
                if ref.max_tts_characters == 0
                else max(ref.max_tts_characters, 2 * d * 40)
            ),
            max_paid_submits=(
                0
                if ref.max_paid_submits == 0
                else max(ref.max_paid_submits, 2 * (3 * m + 1))
            ),
            max_text_calls=ref.max_text_calls,
            max_credits=(
                0
                if ref.max_credits == 0
                else max(ref.max_credits, 2 * ((d + m) * 30 + m * 20))
            ),
        )


@dataclass(frozen=True, slots=True)
class ProjectUsage:
    images: int = 0
    video_seconds: float = 0.0
    tts_characters: int = 0
    paid_submits: int = 0
    text_calls: int = 0

    def with_projection(
        self,
        *,
        images: int = 0,
        video_seconds: float = 0.0,
        tts_characters: int = 0,
        submit: bool = True,
        text_calls: int = 0,
    ) -> "ProjectUsage":
        return ProjectUsage(
            images=self.images + images,
            video_seconds=self.video_seconds + video_seconds,
            tts_characters=self.tts_characters + tts_characters,
            paid_submits=self.paid_submits + (1 if submit else 0),
            text_calls=self.text_calls + text_calls,
        )


class BudgetExceeded(Exception):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code


def assert_budget(
    limits: BudgetLimits,
    usage: ProjectUsage,
    *,
    images: int = 0,
    video_seconds: float = 0.0,
    tts_characters: int = 0,
    submit: bool = True,
    text_calls: int = 0,
) -> None:
    projected = usage.with_projection(
        images=images,
        video_seconds=video_seconds,
        tts_characters=tts_characters,
        submit=submit,
        text_calls=text_calls,
    )
    if images > 0 and projected.images > limits.max_images:
        raise BudgetExceeded(
            "BUDGET_IMAGE_LIMIT",
            f"Project image usage {projected.images} exceeds limit {limits.max_images}.",
        )
    if video_seconds > 0 and projected.video_seconds > limits.max_video_seconds:
        raise BudgetExceeded(
            "BUDGET_VIDEO_SECONDS_LIMIT",
            f"Project video usage {projected.video_seconds:.1f}s exceeds "
            f"limit {limits.max_video_seconds:.1f}s.",
        )
    if tts_characters > 0 and projected.tts_characters > limits.max_tts_characters:
        raise BudgetExceeded(
            "BUDGET_TTS_CHARACTERS_LIMIT",
            f"Project TTS usage {projected.tts_characters} characters exceeds "
            f"limit {limits.max_tts_characters}.",
        )
    if submit and projected.paid_submits > limits.max_paid_submits:
        raise BudgetExceeded(
            "BUDGET_PAID_SUBMIT_LIMIT",
            f"Project paid submits {projected.paid_submits} exceed "
            f"limit {limits.max_paid_submits}.",
        )
    if text_calls > 0 and projected.text_calls > limits.max_text_calls:
        raise BudgetExceeded(
            "BUDGET_TEXT_CALL_LIMIT",
            f"Project text calls {projected.text_calls} exceed "
            f"limit {limits.max_text_calls}.",
        )


def usage_from_events(
    events: Iterable[tuple[str, Mapping[str, Any]]],
) -> ProjectUsage:
    images = 0
    video_seconds = 0.0
    tts_characters = 0
    paid_submits = 0
    text_calls = 0
    for event_type, payload in events:
        if event_type.endswith("text_submit_attempted"):
            text_calls += 1
            continue
        if event_type.endswith("submit_attempted"):
            paid_submits += 1
            continue
        # Only pre-acceptance rejections (charged=False) refund submit counters.
        if event_type.endswith("submit_rejected") and payload.get("charged") is False:
            if payload.get("operation") == "text":
                text_calls = max(0, text_calls - 1)
            else:
                paid_submits = max(0, paid_submits - 1)
            continue
        if (
            event_type.endswith("submit_reconciled")
            and payload.get("resolution") == "confirm_not_charged"
        ):
            if payload.get("operation") == "text":
                text_calls = max(0, text_calls - 1)
            else:
                paid_submits = max(0, paid_submits - 1)
            continue
        if not event_type.endswith("provider_completed"):
            continue
        # Failed calls (whether rejected or post-accept terminal failure) MUST NOT
        # burn output unit caps (images/video_seconds/tts_characters).
        # Post-accept failures also NEVER refund paid_submits/text_calls.
        if payload.get("status") == "failed":
            continue
        operation = payload.get("operation")
        units = payload.get("units")
        units = units if isinstance(units, Mapping) else {}
        if operation == "image":
            images += _integer(units.get("images"))
        elif operation == "video":
            video_seconds += _number(units.get("seconds"))
        elif operation == "tts":
            tts_characters += _integer(units.get("characters"))
    return ProjectUsage(
        images=images,
        video_seconds=video_seconds,
        tts_characters=tts_characters,
        paid_submits=paid_submits,
        text_calls=text_calls,
    )


def budget_snapshot(limits: BudgetLimits, usage: ProjectUsage) -> dict[str, Any]:
    """Legacy 4-dimension snapshot kept stable for M1-3 compatibility tests."""

    def remaining(limit: float, used: float) -> float:
        return max(0.0, float(limit - used))

    return {
        "usage": {
            "images": usage.images,
            "video_seconds": usage.video_seconds,
            "tts_characters": usage.tts_characters,
            "paid_submits": usage.paid_submits,
        },
        "limits": {
            "images": limits.max_images,
            "video_seconds": limits.max_video_seconds,
            "tts_characters": limits.max_tts_characters,
            "paid_submits": limits.max_paid_submits,
        },
        "remaining": {
            "images": remaining(limits.max_images, usage.images),
            "video_seconds": remaining(
                limits.max_video_seconds,
                usage.video_seconds,
            ),
            "tts_characters": remaining(
                limits.max_tts_characters,
                usage.tts_characters,
            ),
            "paid_submits": remaining(
                limits.max_paid_submits,
                usage.paid_submits,
            ),
        },
    }


def detailed_budget_snapshot(
    limits: BudgetLimits,
    usage: ProjectUsage,
    *,
    credits_reserved: int = 0,
    credits_settled: int = 0,
    effective_credit_limit: int | None = None,
) -> dict[str, Any]:
    """Extended 6-dimension budget snapshot with exact exceeded_dimensions list."""

    def remaining(limit: float, used: float) -> float:
        return max(0.0, float(limit - used))

    credit_used = max(0, credits_reserved) + max(0, credits_settled)
    credit_limit = (
        limits.max_credits if effective_credit_limit is None else effective_credit_limit
    )

    usage_map: dict[str, float] = {
        "images": usage.images,
        "video_seconds": usage.video_seconds,
        "tts_characters": usage.tts_characters,
        "paid_submits": usage.paid_submits,
        "text_calls": usage.text_calls,
        "credits": credit_used,
    }
    limits_map: dict[str, float] = {
        "images": limits.max_images,
        "video_seconds": limits.max_video_seconds,
        "tts_characters": limits.max_tts_characters,
        "paid_submits": limits.max_paid_submits,
        "text_calls": limits.max_text_calls,
        "credits": credit_limit,
    }
    remaining_map: dict[str, float | None] = {
        key: remaining(limits_map[key], usage_map[key]) for key in limits_map
    }
    exceeded_dimensions = [
        key for key, rem in remaining_map.items() if rem is not None and rem <= 0
    ]
    return {
        "usage": usage_map,
        "limits": limits_map,
        "remaining": remaining_map,
        "exceeded_dimensions": exceeded_dimensions,
        "exhausted": bool(exceeded_dimensions),
    }


def _number(value: object) -> float:
    if isinstance(value, bool):
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return 0.0
    return 0.0


def _integer(value: object) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return 0
    return 0
