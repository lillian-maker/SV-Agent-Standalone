"""Unit tests for W5-FIX1 observability fixes (V2-OBS-01, V2-OBS-02, V2-OBS-03)."""

from __future__ import annotations

import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import redis as redis_client
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from app.api.health import build_readiness_probes
from app.application import paid_calls_guard
from app.main import create_app
from app.observability import metrics as metrics_module
from app.observability.metrics import METRICS_REGISTRY
from app.settings import settings
from app.worker import celery_app as celery_app_module


def _parse_metric(text: str, name: str) -> str | None:
    for line in text.splitlines():
        if line.startswith(f"{name} "):
            return line.split(" ", 1)[1].strip()
    return None


@pytest.mark.parametrize(
    ("env_enabled", "redis_value", "expected"),
    [
        (True, "false", "0"),
        (True, "0", "0"),
        (True, "invalid-token", "0"),
        (True, "true", "1"),
        (True, None, "1"),
        (False, "true", "0"),
        (False, None, "0"),
    ],
)
async def test_metrics_paid_calls_enabled_matches_paid_calls_guard(
    monkeypatch: pytest.MonkeyPatch,
    env_enabled: bool,
    redis_value: str | None,
    expected: str,
) -> None:
    scrape_token = "w5fix1-metrics-scrape-token"
    monkeypatch.setattr(settings, "metrics_scrape_token", SecretStr(scrape_token))
    monkeypatch.setattr(settings, "paid_calls_enabled", env_enabled)
    monkeypatch.setattr(paid_calls_guard, "_read_redis_override_sync", lambda: redis_value)
    monkeypatch.setattr(metrics_module, "read_reconciler_heartbeat_age_sync", lambda: 2.0)
    monkeypatch.setattr(metrics_module, "read_worker_task_outcomes_redis_sync", dict)

    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get(
            "/metrics",
            headers={"Authorization": f"Bearer {scrape_token}"},
        )
    assert resp.status_code == 200
    assert _parse_metric(resp.text, "sv_agent_paid_calls_enabled") == expected


@pytest.mark.parametrize("env_enabled,expected", [(True, "1"), (False, "0")])
@pytest.mark.parametrize(
    "exc_factory",
    [
        lambda: OSError("redis unreachable"),
        lambda: TimeoutError("redis timeout"),
        lambda: redis_client.RedisError("redis down"),
    ],
)
async def test_metrics_paid_calls_redis_error_matches_guard_fallback(
    monkeypatch: pytest.MonkeyPatch,
    env_enabled: bool,
    expected: str,
    exc_factory: object,
) -> None:
    scrape_token = "w5fix1-metrics-scrape-token"
    monkeypatch.setattr(settings, "metrics_scrape_token", SecretStr(scrape_token))
    monkeypatch.setattr(settings, "paid_calls_enabled", env_enabled)

    def _boom() -> str | None:
        raise exc_factory()  # type: ignore[operator]

    monkeypatch.setattr(paid_calls_guard, "_read_redis_override_sync", _boom)
    monkeypatch.setattr(metrics_module, "read_reconciler_heartbeat_age_sync", lambda: -1.0)
    monkeypatch.setattr(metrics_module, "read_worker_task_outcomes_redis_sync", dict)

    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get(
            "/metrics",
            headers={"Authorization": f"Bearer {scrape_token}"},
        )
    assert resp.status_code == 200
    assert _parse_metric(resp.text, "sv_agent_paid_calls_enabled") == expected


async def test_metrics_exposes_reconciler_heartbeat_age_and_worker_redis_snapshot_without_double_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scrape_token = "w5fix1-metrics-scrape-token"
    monkeypatch.setattr(settings, "metrics_scrape_token", SecretStr(scrape_token))
    monkeypatch.setattr(settings, "paid_calls_enabled", True)
    monkeypatch.setattr(paid_calls_guard, "_read_redis_override_sync", lambda: None)
    monkeypatch.setattr(metrics_module, "read_reconciler_heartbeat_age_sync", lambda: 17.5)
    monkeypatch.setattr(
        metrics_module,
        "read_worker_task_outcomes_redis_sync",
        lambda: {("app.worker.tasks.generate_script", "failure"): 3},
    )

    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r1 = await client.get("/metrics", headers={"Authorization": f"Bearer {scrape_token}"})
        r2 = await client.get("/metrics", headers={"Authorization": f"Bearer {scrape_token}"})

    assert r1.status_code == 200
    assert r2.status_code == 200
    assert _parse_metric(r1.text, "sv_agent_reconciler_last_heartbeat_age_seconds") == "17.5"
    assert (
        'sv_agent_worker_tasks_total{task_name="app.worker.tasks.generate_script",outcome="failure"} 3'
        in r1.text
    )
    assert (
        'sv_agent_worker_tasks_total{task_name="app.worker.tasks.generate_script",outcome="failure"} 3'
        in r2.text
    )


def test_readiness_probes_do_not_include_reconciler() -> None:
    probes = build_readiness_probes(MagicMock())
    assert "reconciler" not in probes
    assert not any("reconciler" in key for key in probes)


def test_reconciler_heartbeat_roundtrip_and_missing_semantics(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store: dict[str, str] = {}

    class _FakeRedis:
        def set(self, key: str, value: str) -> None:
            store[key] = value

        def get(self, key: str) -> str | None:
            return store.get(key)

        def close(self) -> None:
            return None

    monkeypatch.setattr(
        metrics_module.redis_client.Redis,
        "from_url",
        staticmethod(lambda *_a, **_kw: _FakeRedis()),
    )
    # Missing heartbeat -> -1.0
    assert metrics_module.read_reconciler_heartbeat_age_sync(now_ts=1000.0) == -1.0

    # Written heartbeat -> exact age
    metrics_module.write_reconciler_heartbeat_sync(now_ts=950.0)
    assert store[metrics_module.RECONCILER_HEARTBEAT_REDIS_KEY] == "950.0"
    assert metrics_module.read_reconciler_heartbeat_age_sync(now_ts=962.5) == pytest.approx(12.5)

    # Clock skew slightly negative -> clamped to 0.0
    assert metrics_module.read_reconciler_heartbeat_age_sync(now_ts=949.0) == 0.0

    # Unparseable value -> -1.0
    store[metrics_module.RECONCILER_HEARTBEAT_REDIS_KEY] = "not-a-float"
    assert metrics_module.read_reconciler_heartbeat_age_sync(now_ts=1000.0) == -1.0

    # Redis error -> -1.0
    def _fail_from_url(*_a: object, **_kw: object) -> object:
        raise OSError("redis down")

    monkeypatch.setattr(metrics_module.redis_client.Redis, "from_url", staticmethod(_fail_from_url))
    assert metrics_module.read_reconciler_heartbeat_age_sync(now_ts=time.time()) == -1.0


def test_celery_signals_publish_worker_task_outcomes_to_redis(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorded: list[tuple[str, str]] = []
    monkeypatch.setattr(
        celery_app_module,
        "record_worker_task_outcome_redis_sync",
        lambda task_name, outcome: recorded.append((task_name, outcome)),
    )
    task = SimpleNamespace(name="app.worker.tasks.w5fix1_demo")
    celery_app_module._on_task_postrun(task=task, state="SUCCESS")
    celery_app_module._on_task_failure(sender=task)
    assert ("app.worker.tasks.w5fix1_demo", "success") in recorded
    assert ("app.worker.tasks.w5fix1_demo", "failure") in recorded


def test_registry_outbox_dead_letters_current_is_gauge_and_updates_downward() -> None:
    METRICS_REGISTRY.set_outbox_dead_letters_current(4)
    assert "sv_agent_outbox_dead_letters_current 4" in METRICS_REGISTRY.render()
    METRICS_REGISTRY.set_outbox_dead_letters_current(2)
    assert "sv_agent_outbox_dead_letters_current 2" in METRICS_REGISTRY.render()
    METRICS_REGISTRY.set_outbox_dead_letters_current(0)
