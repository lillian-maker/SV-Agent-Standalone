"""Structured JSON logging with correlation context and secret/PII redaction.

Boundary (Soul D-83 / INV-12):
- Server-side operational logs only (DEV-10 P-11). Client/desktop remains zero-telemetry.
- Redacts credentials, tokens, presigned URL query params, prompts, copy, and PII.
"""

from __future__ import annotations

import json
import logging
import re
import sys
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

from app.domain.common.product_identity import load_product_identity

REDACTED = "[REDACTED]"

_CTX_REQUEST_ID: ContextVar[str | None] = ContextVar("log_request_id", default=None)
_CTX_TENANT_ID: ContextVar[str | None] = ContextVar("log_tenant_id", default=None)
_CTX_PROJECT_ID: ContextVar[str | None] = ContextVar("log_project_id", default=None)
_CTX_JOB_ID: ContextVar[str | None] = ContextVar("log_job_id", default=None)
_CTX_CELERY_TASK_ID: ContextVar[str | None] = ContextVar("log_celery_task_id", default=None)

_STANDARD_RECORD_ATTRS: frozenset[str] = frozenset(
    {
        "args",
        "asctime",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "module",
        "msecs",
        "message",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "thread",
        "threadName",
        "taskName",
    }
)

_SENSITIVE_KEY_TOKENS: tuple[str, ...] = (
    "authorization",
    "cookie",
    "set-cookie",
    "token",
    "secret",
    "api_key",
    "apikey",
    "password",
    "passwd",
    "encryption_key",
    "private_key",
    "credential",
    "prompt",
    "voiceover",
    "narration",
    "subtitle",
    "caption",
    "brief",
    "script_text",
    "email",
    "phone",
    "q-ak",
    "q-signature",
    "q-sign-time",
    "q-key-time",
    "x-amz-signature",
    "x-amz-credential",
    "x-access-token",
    "x-settings-token",
    "x-metrics-token",
)

_TEXT_REDACTION_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+"), f"Bearer {REDACTED}"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"), REDACTED),
    (re.compile(r"\bgAAAAA[A-Za-z0-9_-]{20,}"), REDACTED),
    (
        re.compile(
            r"(?i)\b(q-ak|q-signature|q-sign-time|q-key-time|X-Amz-Signature|X-Amz-Credential"
            r"|X-Amz-Security-Token|access_token|refresh_token|id_token|api_key|token|secret"
            r"|password|sig|signature)=[^&\s\"'<>]+"
        ),
        rf"\1={REDACTED}",
    ),
    (re.compile(r"(://[^/\s:@]+:)[^/\s@]+(@)"), rf"\1{REDACTED}\2"),
    (re.compile(r"(?i)\b(app_?id|sub_?app_?id)\s*([=:])\s*\d{6,15}\b"), rf"\1\2{REDACTED}"),
    (re.compile(r"(?i)(get\s+mps\s+id\s+failed\s*:\s*)\d{6,15}\b"), rf"\1{REDACTED}"),
    (re.compile(r"(?i)\b\d{6,15}(\s+get\s+mps\s+id\s+failed)"), rf"{REDACTED}\1"),
)


def _is_sensitive_key(key: str) -> bool:
    normalized = key.strip().lower().replace("_", "-")
    raw_lower = key.strip().lower()
    for token in _SENSITIVE_KEY_TOKENS:
        if token in raw_lower or token.replace("_", "-") in normalized:
            return True
    return False


def redact_text(text: str) -> str:
    result = text
    for pattern, replacement in _TEXT_REDACTION_PATTERNS:
        result = pattern.sub(replacement, result)
    return result


def redact_value(value: Any, *, _depth: int = 0) -> Any:
    if _depth >= 6:
        return REDACTED
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, bytes):
        return f"<bytes len={len(value)}>"
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            if _is_sensitive_key(key_str):
                cleaned[key_str] = REDACTED
            else:
                cleaned[key_str] = redact_value(v, _depth=_depth + 1)
        return cleaned
    if isinstance(value, (list, tuple, set)):
        return [redact_value(item, _depth=_depth + 1) for item in value]
    return redact_text(str(value))


def bind_log_context(
    *,
    request_id: str | None = None,
    tenant_id: str | None = None,
    project_id: str | None = None,
    job_id: str | None = None,
    celery_task_id: str | None = None,
) -> None:
    if request_id is not None:
        _CTX_REQUEST_ID.set(request_id)
    if tenant_id is not None:
        _CTX_TENANT_ID.set(tenant_id)
    if project_id is not None:
        _CTX_PROJECT_ID.set(project_id)
    if job_id is not None:
        _CTX_JOB_ID.set(job_id)
    if celery_task_id is not None:
        _CTX_CELERY_TASK_ID.set(celery_task_id)


def clear_log_context() -> None:
    _CTX_REQUEST_ID.set(None)
    _CTX_TENANT_ID.set(None)
    _CTX_PROJECT_ID.set(None)
    _CTX_JOB_ID.set(None)
    _CTX_CELERY_TASK_ID.set(None)


def get_log_context() -> dict[str, str | None]:
    return {
        "request_id": _CTX_REQUEST_ID.get(),
        "tenant_id": _CTX_TENANT_ID.get(),
        "project_id": _CTX_PROJECT_ID.get(),
        "job_id": _CTX_JOB_ID.get(),
        "celery_task_id": _CTX_CELERY_TASK_ID.get(),
    }


class JsonLogFormatter(logging.Formatter):
    """Single-line JSON formatter with correlation IDs and recursive redaction."""

    def __init__(self, *, service: str | None = None, component: str = "api") -> None:
        super().__init__()
        self._service = service or load_product_identity().service_name
        self._component = component

    def format(self, record: logging.LogRecord) -> str:
        ctx = get_log_context()
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "service": self._service,
            "component": self._component,
            "logger": record.name,
            "event": getattr(record, "event", None),
            "message": redact_text(record.getMessage()),
            "request_id": getattr(record, "request_id", None) or ctx["request_id"],
            "tenant_id": getattr(record, "tenant_id", None) or ctx["tenant_id"],
            "project_id": getattr(record, "project_id", None) or ctx["project_id"],
            "job_id": getattr(record, "job_id", None) or ctx["job_id"],
            "celery_task_id": getattr(record, "celery_task_id", None) or ctx["celery_task_id"],
            "error_code": getattr(record, "error_code", None),
            "duration_ms": getattr(record, "duration_ms", None),
            "status_code": getattr(record, "status_code", None),
        }

        for key, value in record.__dict__.items():
            if key in _STANDARD_RECORD_ATTRS or key in payload or key.startswith("_"):
                continue
            if _is_sensitive_key(key):
                payload[key] = REDACTED
            else:
                payload[key] = redact_value(value)

        if record.exc_info:
            payload["exception"] = redact_text(self.formatException(record.exc_info))
        if record.stack_info:
            payload["stack_info"] = redact_text(record.stack_info)

        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)


def _is_pytest_capture_handler(handler: logging.Handler) -> bool:
    cls_name = type(handler).__name__
    module_name = type(handler).__module__
    return "pytest" in module_name or "LogCaptureHandler" in cls_name


def configure_logging(
    *,
    component: str,
    level: str | None = None,
    log_format: str | None = None,
) -> None:
    """Configure stdout structured JSON (or text) logging without breaking pytest capture."""
    from app.settings import settings

    resolved_level = (level or settings.log_level or "INFO").upper()
    resolved_format = (log_format or settings.log_format or "json").lower()
    service_name = load_product_identity().service_name

    formatter: logging.Formatter
    if resolved_format == "text":
        formatter = logging.Formatter(
            "%(asctime)s %(levelname)s [%(name)s] %(message)s"
        )
    else:
        formatter = JsonLogFormatter(service=service_name, component=component)

    root = logging.getLogger()
    root.setLevel(resolved_level)

    preserved = [h for h in root.handlers if _is_pytest_capture_handler(h)]
    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setLevel(resolved_level)
    stream_handler.setFormatter(formatter)
    root.handlers = [*preserved, stream_handler]

    for logger_name in ("uvicorn", "uvicorn.error", "uvicorn.access", "celery"):
        target = logging.getLogger(logger_name)
        target.setLevel(resolved_level)
        if logger_name == "uvicorn.access":
            # Structured HTTP access logs are emitted by ObservabilityMiddleware without queries.
            target.handlers = [h for h in target.handlers if _is_pytest_capture_handler(h)]
            target.propagate = False
            continue
        target.handlers = [h for h in target.handlers if _is_pytest_capture_handler(h)]
        target.propagate = True
