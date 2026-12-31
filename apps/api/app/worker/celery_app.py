from celery import Celery  # type: ignore[import-untyped]
from celery.signals import (  # type: ignore[import-untyped]
    task_failure,
    task_postrun,
    task_prerun,
    worker_process_init,
)

from app.observability.logging import bind_log_context, clear_log_context, configure_logging
from app.observability.metrics import (
    METRICS_REGISTRY,
    record_worker_task_outcome_redis_sync,
)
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


@worker_process_init.connect  # type: ignore[untyped-decorator]
def _on_worker_process_init(**_kwargs: object) -> None:
    configure_logging(component="worker")


@task_prerun.connect  # type: ignore[untyped-decorator]
def _on_task_prerun(task_id: str | None = None, **_kwargs: object) -> None:
    if task_id:
        bind_log_context(celery_task_id=task_id)


@task_postrun.connect  # type: ignore[untyped-decorator]
def _on_task_postrun(
    task: object | None = None,
    state: str | None = None,
    **_kwargs: object,
) -> None:
    task_name = getattr(task, "name", "unknown") if task is not None else "unknown"
    outcome = (state or "unknown").lower()
    if outcome != "failure":
        METRICS_REGISTRY.inc_worker_task(task_name=str(task_name), outcome=outcome)
        record_worker_task_outcome_redis_sync(str(task_name), outcome)
    clear_log_context()


@task_failure.connect  # type: ignore[untyped-decorator]
def _on_task_failure(sender: object | None = None, **_kwargs: object) -> None:
    task_name = getattr(sender, "name", "unknown") if sender is not None else "unknown"
    METRICS_REGISTRY.inc_worker_task(task_name=str(task_name), outcome="failure")
    record_worker_task_outcome_redis_sync(str(task_name), "failure")
    clear_log_context()
