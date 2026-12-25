from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

DEFAULT_MAX_IMAGES = 4
DEFAULT_MAX_VIDEO_SECONDS = 30.0
DEFAULT_MAX_TTS_CHARACTERS = 2000
DEFAULT_MAX_PAID_SUBMITS = 6


@dataclass(frozen=True, slots=True)
class BudgetLimits:
    max_images: int = DEFAULT_MAX_IMAGES
    max_video_seconds: float = DEFAULT_MAX_VIDEO_SECONDS
    max_tts_characters: int = DEFAULT_MAX_TTS_CHARACTERS
    max_paid_submits: int = DEFAULT_MAX_PAID_SUBMITS

    def __post_init__(self) -> None:
        if self.max_images < 0:
            raise ValueError("max_images must be non-negative")
        if self.max_video_seconds < 0:
            raise ValueError("max_video_seconds must be non-negative")
        if self.max_tts_characters < 0:
            raise ValueError("max_tts_characters must be non-negative")
        if self.max_paid_submits < 0:
            raise ValueError("max_paid_submits must be non-negative")


@dataclass(frozen=True, slots=True)
class ProjectUsage:
    images: int = 0
    video_seconds: float = 0.0
    tts_characters: int = 0
    paid_submits: int = 0

    def with_projection(
        self,
        *,
        images: int = 0,
        video_seconds: float = 0.0,
        tts_characters: int = 0,
        submit: bool = True,
    ) -> "ProjectUsage":
        return ProjectUsage(
            images=self.images + images,
            video_seconds=self.video_seconds + video_seconds,
            tts_characters=self.tts_characters + tts_characters,
            paid_submits=self.paid_submits + (1 if submit else 0),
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
) -> None:
    projected = usage.with_projection(
        images=images,
        video_seconds=video_seconds,
        tts_characters=tts_characters,
        submit=submit,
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


def usage_from_events(
    events: Iterable[tuple[str, Mapping[str, Any]]],
) -> ProjectUsage:
    images = 0
    video_seconds = 0.0
    tts_characters = 0
    paid_submits = 0
    for event_type, payload in events:
        if event_type.endswith("submit_attempted"):
            paid_submits += 1
            continue
        if event_type.endswith("submit_rejected") and payload.get("charged") is False:
            paid_submits = max(0, paid_submits - 1)
            continue
        if (
            event_type.endswith("submit_reconciled")
            and payload.get("resolution") == "confirm_not_charged"
        ):
            paid_submits = max(0, paid_submits - 1)
            continue
        if not event_type.endswith("provider_completed"):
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
    )


def budget_snapshot(limits: BudgetLimits, usage: ProjectUsage) -> dict[str, Any]:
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
