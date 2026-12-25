from uuid import uuid4

import pytest
from celery.exceptions import Retry  # type: ignore[import-untyped]
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.settings import Settings, settings
from app.worker import tasks
from app.worker.celery_app import celery_app
from app.worker.tasks import (
    _is_retry_or_redelivery,
    generate_script,
    import_product,
    run_video_project_step,
)


def test_worker_requeues_tasks_lost_with_a_worker() -> None:
    assert celery_app.conf.task_acks_late is True
    assert celery_app.conf.task_acks_on_failure_or_timeout is False
    assert celery_app.conf.task_reject_on_worker_lost is True


def test_worker_sets_prefetch_recycling_and_visibility_timeout() -> None:
    assert celery_app.conf.worker_prefetch_multiplier == 1
    assert celery_app.conf.worker_max_tasks_per_child == settings.celery_worker_max_tasks_per_child
    assert celery_app.conf.worker_max_tasks_per_child > 0
    visibility_timeout = celery_app.conf.broker_transport_options["visibility_timeout"]
    max_task_time_limit = max(
        celery_app.conf.task_time_limit,
        generate_script.time_limit,
        import_product.time_limit,
        run_video_project_step.time_limit,
    )
    assert visibility_timeout > max_task_time_limit


@pytest.mark.parametrize(
    "task",
    [generate_script, import_product, run_video_project_step],
)
def test_tasks_retry_transient_infrastructure_failures_with_finite_bounds(task: object) -> None:
    assert SQLAlchemyError in task.autoretry_for  # type: ignore[attr-defined]
    assert OSError in task.autoretry_for  # type: ignore[attr-defined]
    assert task.retry_backoff is True  # type: ignore[attr-defined]
    assert isinstance(task.max_retries, int)  # type: ignore[attr-defined]
    assert task.max_retries == settings.celery_task_max_retries  # type: ignore[attr-defined]
    assert task.max_retries > 0  # type: ignore[attr-defined]
    assert isinstance(task.soft_time_limit, int)  # type: ignore[attr-defined]
    assert isinstance(task.time_limit, int)  # type: ignore[attr-defined]
    assert 0 < task.soft_time_limit < task.time_limit  # type: ignore[attr-defined]


def test_retired_generate_video_task_is_not_registered() -> None:
    assert "app.worker.tasks.generate_video" not in celery_app.tasks


def test_settings_rejects_visibility_timeout_not_greater_than_time_limit() -> None:
    with pytest.raises(ValidationError, match="celery_visibility_timeout"):
        Settings(celery_visibility_timeout=480, celery_video_time_limit=480)


def test_celery_retry_is_treated_as_fenced_redelivery() -> None:
    class Request:
        def __init__(self) -> None:
            self.retries = 1
            self.delivery_info: dict[str, object] = {}

    class Task:
        def __init__(self) -> None:
            self.request = Request()

    assert _is_retry_or_redelivery(Task()) is True


def test_database_failure_before_worker_start_is_autoretried(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    failure = SQLAlchemyError("database unavailable before job start")

    async def fail_before_start(_job_id: object, *, allow_retry: bool = False) -> None:
        del allow_retry
        raise failure

    retried: list[BaseException] = []

    def retry(*, exc: BaseException, **_kwargs: object) -> None:
        retried.append(exc)
        raise Retry()

    monkeypatch.setattr(tasks, "_run_generation", fail_before_start)
    tid = uuid4()

    async def _allow_tenant(**_kwargs: object) -> tuple[bool, object]:
        return True, tid

    monkeypatch.setattr(tasks, "_validate_worker_entity_tenant", _allow_tenant)
    monkeypatch.setattr(generate_script, "retry", retry)

    with pytest.raises(Retry):
        generate_script.run(str(uuid4()), str(tid))

    assert retried == [failure]
