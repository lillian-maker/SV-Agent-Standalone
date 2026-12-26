"""Server-side structured logging and Prometheus metrics (DEV-10 P-11 / D-83)."""

from app.observability.logging import (
    JsonLogFormatter,
    bind_log_context,
    clear_log_context,
    configure_logging,
    get_log_context,
    redact_text,
    redact_value,
)
from app.observability.metrics import (
    METRICS_REGISTRY,
    render_metrics,
)

__all__ = [
    "METRICS_REGISTRY",
    "JsonLogFormatter",
    "bind_log_context",
    "clear_log_context",
    "configure_logging",
    "get_log_context",
    "redact_text",
    "redact_value",
    "render_metrics",
]
