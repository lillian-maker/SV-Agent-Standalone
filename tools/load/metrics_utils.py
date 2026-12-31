"""Pure statistical, telemetry, and leak-slope helpers for tools/load."""

from __future__ import annotations

import csv
import json
import math
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def percentile(values: list[float], p: float) -> float:
    """Linear-interpolated percentile (p in [0, 100]). Returns 0.0 for empty input."""
    if not values:
        return 0.0
    if p <= 0:
        return float(min(values))
    if p >= 100:
        return float(max(values))
    ordered = sorted(values)
    k = (len(ordered) - 1) * (p / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return float(ordered[int(k)])
    return float(ordered[f] * (c - k) + ordered[c] * (k - f))


@dataclass(frozen=True)
class StepSummary:
    scenario: str
    concurrency: int
    total_requests: int
    ok_requests: int
    error_requests: int
    duration_seconds: float
    rps: float
    p50_ms: float
    p95_ms: float
    p99_ms: float
    max_ms: float
    mean_ms: float
    status_counts: dict[str, int]
    error_codes: dict[str, int]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def summarize_latencies(
    *,
    scenario: str,
    concurrency: int,
    latencies_ms: list[float],
    status_counts: dict[str, int],
    error_codes: dict[str, int],
    duration_seconds: float,
    ok_statuses: frozenset[int] = frozenset({200, 201, 202, 204}),
) -> StepSummary:
    total = sum(status_counts.values())
    ok = sum(count for code, count in status_counts.items() if code.isdigit() and int(code) in ok_statuses)
    err = total - ok
    dur = max(duration_seconds, 1e-6)
    return StepSummary(
        scenario=scenario,
        concurrency=concurrency,
        total_requests=total,
        ok_requests=ok,
        error_requests=err,
        duration_seconds=round(dur, 3),
        rps=round(total / dur, 2),
        p50_ms=round(percentile(latencies_ms, 50), 2),
        p95_ms=round(percentile(latencies_ms, 95), 2),
        p99_ms=round(percentile(latencies_ms, 99), 2),
        max_ms=round(max(latencies_ms) if latencies_ms else 0.0, 2),
        mean_ms=round(sum(latencies_ms) / len(latencies_ms) if latencies_ms else 0.0, 2),
        status_counts=dict(sorted(status_counts.items())),
        error_codes=dict(sorted(error_codes.items())),
    )


def linear_slope(xs: list[float], ys: list[float]) -> float:
    """Return OLS slope dy/dx. Returns 0.0 if insufficient variance."""
    n = len(xs)
    if n < 2 or n != len(ys):
        return 0.0
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    denom = sum((x - mean_x) ** 2 for x in xs)
    if denom <= 1e-12:
        return 0.0
    numer = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=True))
    return numer / denom


def analyze_soak_series(
    samples: list[dict[str, Any]],
    *,
    metric_key: str,
    time_key: str = "elapsed_s",
) -> dict[str, float]:
    """Compute baseline, final, delta, peak, and slope per hour for a soak metric."""
    xs: list[float] = []
    ys: list[float] = []
    for row in samples:
        x = row.get(time_key)
        y = row.get(metric_key)
        if isinstance(x, (int, float)) and isinstance(y, (int, float)) and not math.isnan(y):
            xs.append(float(x))
            ys.append(float(y))
    if not ys:
        return {"count": 0.0, "start": 0.0, "end": 0.0, "delta": 0.0, "peak": 0.0, "slope_per_hour": 0.0}
    slope_per_sec = linear_slope(xs, ys)
    # Use median of first 3 samples and last 3 samples when available to reduce noise
    head_slice = sorted(ys[: min(3, len(ys))])
    tail_slice = sorted(ys[-min(3, len(ys)) :])
    start_val = head_slice[len(head_slice) // 2]
    end_val = tail_slice[len(tail_slice) // 2]
    return {
        "count": float(len(ys)),
        "start": round(start_val, 3),
        "end": round(end_val, 3),
        "delta": round(end_val - start_val, 3),
        "peak": round(max(ys), 3),
        "slope_per_hour": round(slope_per_sec * 3600.0, 4),
    }


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    fieldnames: list[str] = []
    seen: set[str] = set()
    for row in rows:
        for key in row:
            if key not in seen:
                seen.add(key)
                fieldnames.append(key)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in fieldnames})
