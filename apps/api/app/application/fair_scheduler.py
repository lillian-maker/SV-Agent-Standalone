"""Queue constants and fair-scheduling helpers for video project outbox (B8 / AD-11)."""

from __future__ import annotations

from app.settings import settings

QUEUE_VIDEO_INTERACTIVE = "video_interactive"
QUEUE_VIDEO_BATCH = "video_batch"
QUEUE_LEGACY_DEFAULT = "celery"

ALLOWED_VIDEO_QUEUES: frozenset[str] = frozenset(
    {QUEUE_VIDEO_INTERACTIVE, QUEUE_VIDEO_BATCH, QUEUE_LEGACY_DEFAULT}
)


def default_max_batch_in_flight_per_tenant() -> int:
    return max(1, int(settings.scheduler_max_batch_in_flight_per_tenant))


def normalize_video_queue(queue_name: str | None) -> str:
    cleaned = (queue_name or "").strip()
    if cleaned in ALLOWED_VIDEO_QUEUES:
        return cleaned
    return QUEUE_VIDEO_INTERACTIVE


def queue_for_project(*, is_batch: bool) -> str:
    return QUEUE_VIDEO_BATCH if is_batch else QUEUE_VIDEO_INTERACTIVE
