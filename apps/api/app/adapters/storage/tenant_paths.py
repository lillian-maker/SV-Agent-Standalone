from __future__ import annotations

from pathlib import Path
from uuid import UUID


def tenant_project_relative_prefix(tenant_id: UUID, project_id: UUID) -> str:
    return f"tenants/{tenant_id}/{project_id}"


def tenant_motion_reference_relative_path(tenant_id: UUID, filename: str) -> str:
    return f"tenants/{tenant_id}/motion-references/{filename}"


def _normalize_rel_path(storage_path: str) -> str | None:
    if not storage_path or storage_path.startswith("/") or "\\" in storage_path:
        return None
    parts = storage_path.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        return None
    return "/".join(parts)


def validate_project_storage_path(
    storage_path: str,
    *,
    tenant_id: UUID,
    project_id: UUID,
) -> str | None:
    """Validate that a project storage_path stays inside the tenant/project boundary.

    Accepts both:
    - New tenant-prefixed paths: ``tenants/{tenant_id}/{project_id}/...``
    - Legacy pre-M2-2 paths (for read compatibility after DB ownership check):
      ``{project_id}/...``
    """
    normalized = _normalize_rel_path(storage_path)
    if normalized is None:
        return None
    tenant_prefix = f"tenants/{tenant_id}/{project_id}/"
    legacy_prefix = f"{project_id}/"
    if normalized.startswith("tenants/"):
        return normalized if normalized.startswith(tenant_prefix) else None
    return normalized if normalized.startswith(legacy_prefix) else None


def validate_video_generation_storage_path(
    storage_path: str,
    *,
    tenant_id: UUID,
    generation_id: UUID,
) -> str | None:
    normalized = _normalize_rel_path(storage_path)
    if normalized is None:
        return None
    tenant_prefix = f"tenants/{tenant_id}/{generation_id}/"
    legacy_prefix = f"{generation_id}/"
    if normalized.startswith("tenants/"):
        return normalized if normalized.startswith(tenant_prefix) else None
    return normalized if normalized.startswith(legacy_prefix) else None


def resolve_within_root(output_root: Path, relative_path: str) -> Path | None:
    resolved_root = output_root.resolve()
    candidate = (resolved_root / relative_path).resolve()
    if not candidate.is_relative_to(resolved_root) or candidate == resolved_root:
        return None
    return candidate
