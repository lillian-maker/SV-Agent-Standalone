from celery import Celery  # type: ignore[import-untyped]

from app.settings import settings

celery_app = Celery(
    "reverse_engineer_mode",
    broker=settings.redis_url,
    backend=settings.redis_url,
    include=["app.worker.tasks"],
)
celery_app.conf.update(
    accept_content=["json"],
    task_serializer="json",
    result_serializer="json",
    task_acks_late=True,
    task_acks_on_failure_or_timeout=False,
    task_reject_on_worker_lost=True,
    task_track_started=True,
    task_soft_time_limit=settings.celery_video_soft_time_limit,
    task_time_limit=settings.celery_video_time_limit,
    worker_prefetch_multiplier=settings.celery_worker_prefetch_multiplier,
    worker_max_tasks_per_child=settings.celery_worker_max_tasks_per_child,
    broker_transport_options={
        "visibility_timeout": settings.celery_visibility_timeout,
    },
    timezone="UTC",
)
