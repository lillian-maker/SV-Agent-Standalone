"""Zero-dependency Prometheus Text Exposition Format 0.0.4 registry (D2=A).

All metrics intentionally enforce low-cardinality operational labels only
(no tenant_id, project_id, prompts, tokens, or PII — Soul D-83 / INV-12).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass, field

import redis as redis_client

from app.settings import settings

RECONCILER_HEARTBEAT_REDIS_KEY = "rem:ops:reconciler:last_heartbeat_ts"
WORKER_TASKS_METRICS_REDIS_KEY = "rem:ops:metrics:worker_tasks"
_WORKER_TASK_FIELD_SEP = "\x1f"

_HTTP_DURATION_BUCKETS: tuple[float, ...] = (
    0.005,
    0.01,
    0.025,
    0.05,
    0.1,
    0.25,
    0.5,
    1.0,
    2.5,
    5.0,
    10.0,
)


def _escape_label_value(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def _format_labels(label_names: tuple[str, ...], values: tuple[str, ...]) -> str:
    if not label_names:
        return ""
    pairs = ",".join(
        f'{name}="{_escape_label_value(val)}"'
        for name, val in zip(label_names, values, strict=True)
    )
    return f"{{{pairs}}}"


def _format_number(value: float) -> str:
    if value == int(value):
        return str(int(value))
    return f"{value:.6f}".rstrip("0").rstrip(".")


@dataclass
class CounterMetric:
    name: str
    help_text: str
    label_names: tuple[str, ...] = ()
    _values: dict[tuple[str, ...], float] = field(default_factory=dict)

    def inc(self, amount: float = 1.0, **labels: str) -> None:
        if amount < 0:
            raise ValueError("Counter increment must be non-negative")
        key = tuple(str(labels[n]) for n in self.label_names)
        self._values[key] = self._values.get(key, 0.0) + amount

    def get(self, **labels: str) -> float:
        key = tuple(str(labels[n]) for n in self.label_names)
        return self._values.get(key, 0.0)

    def set(self, value: float, **labels: str) -> None:
        key = tuple(str(labels[n]) for n in self.label_names)
        self._values[key] = float(value)

    def replace_values(self, mapping: Mapping[tuple[str, ...], float]) -> None:
        self._values = {k: float(v) for k, v in mapping.items()}

    def render(self) -> list[str]:
        lines = [
            f"# HELP {self.name} {self.help_text}",
            f"# TYPE {self.name} counter",
        ]
        if not self._values and not self.label_names:
            lines.append(f"{self.name} 0")
            return lines
        for key in sorted(self._values):
            lines.append(
                f"{self.name}{_format_labels(self.label_names, key)} "
                f"{_format_number(self._values[key])}"
            )
        return lines


@dataclass
class GaugeMetric:
    name: str
    help_text: str
    label_names: tuple[str, ...] = ()
    _values: dict[tuple[str, ...], float] = field(default_factory=dict)

    def set(self, value: float, **labels: str) -> None:
        key = tuple(str(labels[n]) for n in self.label_names)
        self._values[key] = float(value)

    def get(self, **labels: str) -> float:
        key = tuple(str(labels[n]) for n in self.label_names)
        return self._values.get(key, 0.0)

    def replace_values(self, mapping: Mapping[tuple[str, ...], float]) -> None:
        self._values = {k: float(v) for k, v in mapping.items()}

    def render(self) -> list[str]:
        lines = [
            f"# HELP {self.name} {self.help_text}",
            f"# TYPE {self.name} gauge",
        ]
        if not self._values and not self.label_names:
            lines.append(f"{self.name} 0")
            return lines
        for key in sorted(self._values):
            lines.append(
                f"{self.name}{_format_labels(self.label_names, key)} "
                f"{_format_number(self._values[key])}"
            )
        return lines


@dataclass
class HistogramMetric:
    name: str
    help_text: str
    label_names: tuple[str, ...] = ()
    buckets: tuple[float, ...] = _HTTP_DURATION_BUCKETS
    _counts: dict[tuple[str, ...], list[int]] = field(default_factory=dict)
    _sums: dict[tuple[str, ...], float] = field(default_factory=dict)
    _totals: dict[tuple[str, ...], int] = field(default_factory=dict)

    def observe(self, value: float, **labels: str) -> None:
        key = tuple(str(labels[n]) for n in self.label_names)
        counts = self._counts.get(key)
        if counts is None:
            counts = [0] * len(self.buckets)
            self._counts[key] = counts
            self._sums[key] = 0.0
            self._totals[key] = 0
        for idx, bound in enumerate(self.buckets):
            if value <= bound:
                counts[idx] += 1
        self._sums[key] += float(value)
        self._totals[key] += 1

    def render(self) -> list[str]:
        lines = [
            f"# HELP {self.name} {self.help_text}",
            f"# TYPE {self.name} histogram",
        ]
        for key in sorted(self._counts):
            counts = self._counts[key]
            for bound, count in zip(self.buckets, counts, strict=True):
                le_labels = (*self.label_names, "le")
                le_vals = (*key, _format_number(bound))
                lines.append(
                    f"{self.name}_bucket{_format_labels(le_labels, le_vals)} {count}"
                )
            inf_labels = (*self.label_names, "le")
            inf_vals = (*key, "+Inf")
            lines.append(
                f"{self.name}_bucket{_format_labels(inf_labels, inf_vals)} {self._totals[key]}"
            )
            lbl = _format_labels(self.label_names, key)
            lines.append(f"{self.name}_sum{lbl} {_format_number(self._sums[key])}")
            lines.append(f"{self.name}_count{lbl} {self._totals[key]}")
        return lines


class MetricsRegistry:
    """Thread-safe registry for core SV-Agent operational metrics."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.http_requests_total = CounterMetric(
            "sv_agent_http_requests_total",
            "Total HTTP requests handled by the API.",
            ("method", "route", "status_class"),
        )
        self.http_request_duration_seconds = HistogramMetric(
            "sv_agent_http_request_duration_seconds",
            "HTTP request latency in seconds.",
            ("method", "route"),
        )
        self.readiness_status = GaugeMetric(
            "sv_agent_readiness_status",
            "Overall /health/ready status (1=ready, 0=not ready).",
        )
        self.readiness_dependency_up = GaugeMetric(
            "sv_agent_readiness_dependency_up",
            "Individual /health/ready dependency status (1=ok/skipped, 0=failed).",
            ("dependency",),
        )
        self.paid_calls_enabled = GaugeMetric(
            "sv_agent_paid_calls_enabled",
            "Global paid calls kill switch state (1=enabled, 0=disabled).",
        )
        self.paid_calls_blocked_total = CounterMetric(
            "sv_agent_paid_calls_blocked_total",
            "Total paid external calls blocked by REM_PAID_CALLS_ENABLED kill switch.",
            ("operation",),
        )
        self.outbox_dead_letters_current = GaugeMetric(
            "sv_agent_outbox_dead_letters_current",
            "Current number of outbox rows in dead-letter state across PostgreSQL outbox tables.",
        )
        self.reconciler_last_heartbeat_age_seconds = GaugeMetric(
            "sv_agent_reconciler_last_heartbeat_age_seconds",
            "Seconds elapsed since the reconciler last completed a pass (-1 if never observed or unreadable).",
        )
        self.worker_tasks_total = CounterMetric(
            "sv_agent_worker_tasks_total",
            "Total Celery worker task executions by task name and outcome.",
            ("task_name", "outcome"),
        )
        # B8 / AD-11 low-cardinality metrics (strictly NO tenant_id label).
        self.quota_rejected_total = CounterMetric(
            "sv_agent_quota_rejected_total",
            "Total requests rejected by tenant quota enforcement.",
            ("reason", "channel"),
        )
        self.fair_scheduler_deferred_total = CounterMetric(
            "sv_agent_fair_scheduler_deferred_total",
            "Total video project outbox events deferred by fair scheduling.",
            ("queue_name",),
        )
        self.batch_shared_artifact_reused_total = CounterMetric(
            "sv_agent_batch_shared_artifact_reused_total",
            "Total batch shared artifact cache hits reused by consumer variants.",
            ("artifact_kind",),
        )
        self.reference_video_purge_failures_total = CounterMetric(
            "sv_agent_reference_video_purge_failures_total",
            "Total failed reference video purge deletions awaiting retry.",
            ("reason",),
        )
        self.stalled_assembly_recovered_total = CounterMetric(
            "sv_agent_stalled_assembly_recovered_total",
            "Total stalled auto-assembly steps recovered by reconciler.",
            ("reason",),
        )
        self.reconciler_phase_failures_total = CounterMetric(
            "sv_agent_reconciler_phase_failures_total",
            "Total non-fatal reconciler phase failures skipped to keep the pass running.",
            ("phase",),
        )
        self.provider_account_not_ready_total = CounterMetric(
            "sv_agent_provider_account_not_ready_total",
            "Total upstream provider HTTP 402 / account-not-ready rejections.",
            ("provider", "operation"),
        )
        self.paid_calls_enabled.set(1.0)
        self.readiness_status.set(1.0)
        self.reconciler_last_heartbeat_age_seconds.set(-1.0)

    def record_http_request(
        self,
        *,
        method: str,
        route: str,
        status_code: int,
        duration_seconds: float,
    ) -> None:
        status_class = f"{status_code // 100}xx" if 100 <= status_code <= 599 else "other"
        with self._lock:
            self.http_requests_total.inc(
                method=method.upper(),
                route=route,
                status_class=status_class,
            )
            self.http_request_duration_seconds.observe(
                max(0.0, duration_seconds),
                method=method.upper(),
                route=route,
            )

    def record_readiness(self, *, ready: bool, checks: dict[str, str]) -> None:
        with self._lock:
            self.readiness_status.set(1.0 if ready else 0.0)
            for dep, state in checks.items():
                self.readiness_dependency_up.set(
                    1.0 if state in {"ok", "skipped"} else 0.0,
                    dependency=dep,
                )

    def set_paid_calls_enabled(self, enabled: bool) -> None:
        with self._lock:
            self.paid_calls_enabled.set(1.0 if enabled else 0.0)

    def inc_paid_calls_blocked(self, operation: str) -> None:
        with self._lock:
            self.paid_calls_blocked_total.inc(operation=operation)

    def set_outbox_dead_letters_current(self, count: int) -> None:
        with self._lock:
            self.outbox_dead_letters_current.set(float(max(0, count)))

    def set_reconciler_last_heartbeat_age_seconds(self, age_seconds: float) -> None:
        with self._lock:
            self.reconciler_last_heartbeat_age_seconds.set(float(age_seconds))

    def inc_worker_task(self, *, task_name: str, outcome: str) -> None:
        with self._lock:
            self.worker_tasks_total.inc(task_name=task_name, outcome=outcome)

    def set_worker_tasks_snapshot(self, counts: Mapping[tuple[str, str], int]) -> None:
        """Merge a cross-process worker task snapshot monotonically (never decreases or drops keys)."""
        with self._lock:
            merged: dict[tuple[str, ...], float] = dict(self.worker_tasks_total._values)
            for key, val in counts.items():
                candidate = float(max(0, val))
                prev = merged.get(key, 0.0)
                merged[key] = max(prev, candidate)
            self.worker_tasks_total.replace_values(merged)

    def inc_quota_rejected(self, *, reason: str, channel: str) -> None:
        with self._lock:
            self.quota_rejected_total.inc(reason=reason, channel=channel)

    def inc_fair_scheduler_deferred(self, *, queue_name: str) -> None:
        with self._lock:
            self.fair_scheduler_deferred_total.inc(queue_name=queue_name)

    def inc_batch_shared_artifact_reused(self, *, artifact_kind: str) -> None:
        with self._lock:
            self.batch_shared_artifact_reused_total.inc(artifact_kind=artifact_kind)
    def inc_reference_video_purge_failure(self, *, reason: str) -> None:
        with self._lock:
            self.reference_video_purge_failures_total.inc(reason=reason or "unknown")

    def inc_stalled_assembly_recovered(self, *, reason: str = "lease_expired") -> None:
        with self._lock:
            self.stalled_assembly_recovered_total.inc(reason=reason or "lease_expired")

    def inc_reconciler_phase_failure(self, *, phase: str) -> None:
        with self._lock:
            self.reconciler_phase_failures_total.inc(phase=phase or "unknown")

    def inc_provider_account_not_ready(self, *, provider: str, operation: str) -> None:
        with self._lock:
            self.provider_account_not_ready_total.inc(
                provider=provider or "unknown",
                operation=operation or "unknown",
            )

    def render(self) -> str:
        with self._lock:
            sections: tuple[CounterMetric | GaugeMetric | HistogramMetric, ...] = (
                self.http_requests_total,
                self.http_request_duration_seconds,
                self.readiness_status,
                self.readiness_dependency_up,
                self.paid_calls_enabled,
                self.paid_calls_blocked_total,
                self.outbox_dead_letters_current,
                self.reconciler_last_heartbeat_age_seconds,
                self.worker_tasks_total,
                self.quota_rejected_total,
                self.fair_scheduler_deferred_total,
                self.batch_shared_artifact_reused_total,
                self.reference_video_purge_failures_total,
                self.stalled_assembly_recovered_total,
                self.reconciler_phase_failures_total,
                self.provider_account_not_ready_total,
            )
            lines: list[str] = []
            for metric in sections:
                lines.extend(metric.render())
            return "\n".join(lines) + "\n"


METRICS_REGISTRY = MetricsRegistry()


def render_metrics() -> str:
    return METRICS_REGISTRY.render()


def record_worker_task_outcome_redis_sync(task_name: str, outcome: str) -> None:
    """Best-effort cross-process worker outcome publish to Redis (never raises)."""
    client = redis_client.Redis.from_url(
        settings.redis_url,
        socket_connect_timeout=0.2,
        socket_timeout=0.2,
        decode_responses=True,
    )
    field_key = f"{task_name}{_WORKER_TASK_FIELD_SEP}{outcome}"
    try:
        client.hincrby(WORKER_TASKS_METRICS_REDIS_KEY, field_key, 1)
    except (redis_client.RedisError, OSError, TimeoutError):
        return
    finally:
        client.close()


def read_worker_task_outcomes_redis_sync() -> dict[tuple[str, str], int] | None:
    """Read cross-process worker task outcome counters from Redis (None on error, {} if empty)."""
    try:
        client = redis_client.Redis.from_url(
            settings.redis_url,
            socket_connect_timeout=0.2,
            socket_timeout=0.2,
            decode_responses=True,
        )
        try:
            raw: object = client.hgetall(WORKER_TASKS_METRICS_REDIS_KEY)
        finally:
            client.close()
    except (redis_client.RedisError, OSError, TimeoutError):
        return None
    if not isinstance(raw, dict):
        return None
    out: dict[tuple[str, str], int] = {}
    for field_key, val in raw.items():
        if _WORKER_TASK_FIELD_SEP not in str(field_key):
            continue
        task_name, outcome = str(field_key).split(_WORKER_TASK_FIELD_SEP, 1)
        try:
            out[(task_name, outcome)] = max(0, int(val))
        except (TypeError, ValueError):
            continue
    return out


def write_reconciler_heartbeat_sync(now_ts: float | None = None) -> None:
    """Persist the latest completed reconciler pass Unix timestamp in Redis."""
    ts = float(now_ts) if now_ts is not None else time.time()
    client = redis_client.Redis.from_url(
        settings.redis_url,
        socket_connect_timeout=0.5,
        socket_timeout=0.5,
        decode_responses=True,
    )
    try:
        client.set(RECONCILER_HEARTBEAT_REDIS_KEY, str(ts))
    finally:
        client.close()


def read_reconciler_heartbeat_age_sync(now_ts: float | None = None) -> float:
    """Return seconds since last reconciler pass, or -1.0 if missing/unreadable."""
    try:
        client = redis_client.Redis.from_url(
            settings.redis_url,
            socket_connect_timeout=0.2,
            socket_timeout=0.2,
            decode_responses=True,
        )
        try:
            raw = client.get(RECONCILER_HEARTBEAT_REDIS_KEY)
        finally:
            client.close()
    except (redis_client.RedisError, OSError, TimeoutError):
        return -1.0
    if raw is None:
        return -1.0
    try:
        last_ts = float(str(raw).strip())
    except ValueError:
        return -1.0
    current = float(now_ts) if now_ts is not None else time.time()
    return max(0.0, current - last_ts)
