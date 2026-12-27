"""Strict read-only ecosystem context pointers (B5 / AD-7).

Five pointers flow verbatim from desktop/embed/MCP entrypoints into projects
and out into immutable delivery envelopes:
- ``tenant_id`` (UUID, must match authenticated workspace tenant)
- ``scope_id`` (optional opaque string)
- ``matter_id`` (optional opaque string)
- ``case_id`` (optional opaque string)
- ``metric_version`` (optional opaque string)

No inference, no mutation, no existence lookup, and no outbound writes.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from uuid import UUID

ALLOWED_POINTER_KEYS: frozenset[str] = frozenset(
    {"tenant_id", "scope_id", "matter_id", "case_id", "metric_version"}
)
_OPTIONAL_KEYS: tuple[str, ...] = ("scope_id", "matter_id", "case_id", "metric_version")
_POINTER_VALUE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")


class ContextPointerValidationError(ValueError):
    """Raised when incoming context pointers fail format or tenant-match checks."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


@dataclass(frozen=True, slots=True)
class EcosystemContextPointers:
    """Immutable validated ecosystem context pointer bundle."""

    tenant_id: UUID
    scope_id: str | None = None
    matter_id: str | None = None
    case_id: str | None = None
    metric_version: str | None = None

    def to_dict(self) -> dict[str, str | None]:
        return {
            "tenant_id": str(self.tenant_id),
            "scope_id": self.scope_id,
            "matter_id": self.matter_id,
            "case_id": self.case_id,
            "metric_version": self.metric_version,
        }


def _validate_opaque_pointer(field_name: str, raw: Any) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ContextPointerValidationError(
            "CONTEXT_POINTER_INVALID",
            f"{field_name} must be a string or null.",
        )
    if raw != raw.strip() or not raw:
        raise ContextPointerValidationError(
            "CONTEXT_POINTER_INVALID",
            f"{field_name} must not be empty or contain surrounding whitespace.",
        )
    lowered = raw.lower()
    if ".." in raw or "://" in raw or "\\" in raw or any(ord(ch) < 32 for ch in raw):
        raise ContextPointerValidationError(
            "CONTEXT_POINTER_INVALID",
            f"{field_name} contains forbidden path, URL, or control characters.",
        )
    if lowered.startswith(("http:", "https:", "javascript:", "file:")):
        raise ContextPointerValidationError(
            "CONTEXT_POINTER_INVALID",
            f"{field_name} must be an opaque pointer, not a URL.",
        )
    if not _POINTER_VALUE_RE.fullmatch(raw):
        raise ContextPointerValidationError(
            "CONTEXT_POINTER_INVALID",
            f"{field_name} format is invalid (allowed: 1-128 ASCII identifier chars).",
        )
    return raw


def validate_context_pointers(
    raw: EcosystemContextPointers | Mapping[str, Any] | None,
    *,
    authenticated_tenant_id: UUID,
) -> EcosystemContextPointers:
    """Validate and freeze the five read-only ecosystem context pointers."""
    if raw is None:
        return EcosystemContextPointers(tenant_id=authenticated_tenant_id)

    if isinstance(raw, EcosystemContextPointers):
        if raw.tenant_id != authenticated_tenant_id:
            raise ContextPointerValidationError(
                "ACCOUNT_MISMATCH",
                "Context tenant_id does not match the active workspace.",
            )
        return EcosystemContextPointers(
            tenant_id=authenticated_tenant_id,
            scope_id=_validate_opaque_pointer("scope_id", raw.scope_id),
            matter_id=_validate_opaque_pointer("matter_id", raw.matter_id),
            case_id=_validate_opaque_pointer("case_id", raw.case_id),
            metric_version=_validate_opaque_pointer("metric_version", raw.metric_version),
        )

    if not isinstance(raw, Mapping):
        raise ContextPointerValidationError(
            "CONTEXT_POINTER_INVALID",
            "context_pointers must be a JSON object.",
        )

    extra_keys = sorted(str(k) for k in raw if k not in ALLOWED_POINTER_KEYS)
    if extra_keys:
        raise ContextPointerValidationError(
            "CONTEXT_POINTER_INVALID",
            f"Unexpected context pointer field(s): {', '.join(extra_keys)}.",
        )

    raw_tenant = raw.get("tenant_id")
    if raw_tenant is not None:
        try:
            parsed_tenant = raw_tenant if isinstance(raw_tenant, UUID) else UUID(str(raw_tenant))
        except (ValueError, TypeError) as exc:
            raise ContextPointerValidationError(
                "CONTEXT_POINTER_INVALID",
                "tenant_id must be a valid UUID.",
            ) from exc
        if parsed_tenant != authenticated_tenant_id:
            raise ContextPointerValidationError(
                "ACCOUNT_MISMATCH",
                "Context tenant_id does not match the active workspace.",
            )

    validated = {key: _validate_opaque_pointer(key, raw.get(key)) for key in _OPTIONAL_KEYS}
    return EcosystemContextPointers(
        tenant_id=authenticated_tenant_id,
        scope_id=validated["scope_id"],
        matter_id=validated["matter_id"],
        case_id=validated["case_id"],
        metric_version=validated["metric_version"],
    )


def project_persisted_context_pointers(
    raw: Mapping[str, Any] | None,
    *,
    authenticated_tenant_id: UUID,
) -> EcosystemContextPointers:
    """Read-only projection of persisted context pointers without mutation or inference."""
    data = raw if isinstance(raw, Mapping) else {}
    return EcosystemContextPointers(
        tenant_id=authenticated_tenant_id,
        scope_id=data.get("scope_id") if isinstance(data.get("scope_id"), str) else None,
        matter_id=data.get("matter_id") if isinstance(data.get("matter_id"), str) else None,
        case_id=data.get("case_id") if isinstance(data.get("case_id"), str) else None,
        metric_version=(
            data.get("metric_version") if isinstance(data.get("metric_version"), str) else None
        ),
    )
