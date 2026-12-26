from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import unquote, urlparse
from uuid import UUID

_TENANT_MOTION_KEY_RE = re.compile(
    r"^tenants/([0-9a-fA-F-]{36})/motion-references/([^/\\?#\x00-\x1f]+)$"
)


def tenant_project_relative_prefix(tenant_id: UUID, project_id: UUID) -> str:
    return f"tenants/{tenant_id}/{project_id}"


def tenant_motion_reference_relative_path(tenant_id: UUID, filename: str) -> str:
    return f"tenants/{tenant_id}/motion-references/{filename}"


def parse_tenant_motion_reference_key(
    object_key: str,
) -> tuple[UUID, str] | None:
    """Parse ``tenants/{uuid}/motion-references/{filename}`` safely."""
    normalized = _normalize_rel_path(object_key)
    if normalized is None:
        return None
    match = _TENANT_MOTION_KEY_RE.match(normalized)
    if match is None:
        return None
    filename = match.group(2)
    if filename.startswith("."):
        return None
    try:
        parsed_tenant = UUID(match.group(1))
    except ValueError:
        return None
    return parsed_tenant, filename


def extract_motion_key_from_cos_url(
    url: str,
    *,
    cos_host: str,
    prefixes: tuple[str, ...],
) -> tuple[UUID, str, str, bool] | None:
    """Extract (owner_tenant_id, relative_key, raw_key, matched_legacy) from a COS URL.

    Returns None when the URL does not point to this COS host or does not match
    a ``tenants/{uuid}/motion-references/{filename}`` key under any known prefix.
    """
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != cos_host.lower():
        return None
    path = unquote(parsed.path).lstrip("/")
    ordered = [(p.strip().strip("/"), idx > 0) for idx, p in enumerate(prefixes) if p.strip("/")]
    for prefix, is_legacy in ordered:
        marker = f"{prefix}/"
        if path.startswith(marker):
            relative = path[len(marker) :]
            parsed_key = parse_tenant_motion_reference_key(relative)
            if parsed_key is not None:
                return parsed_key[0], relative, path, is_legacy
    parsed_key = parse_tenant_motion_reference_key(path)
    if parsed_key is not None:
        return parsed_key[0], path, path, False
    return None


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


def resolve_within_subdir(
    output_root: Path,
    subdir_rel: str,
    candidate: Path,
) -> Path | None:
    """Resolve ``candidate`` and enforce strict containment inside ``output_root/subdir_rel``.

    Rejects symlink escapes targeting files outside the tenant/project/category directory.
    """
    normalized_subdir = _normalize_rel_path(subdir_rel)
    if normalized_subdir is None:
        return None
    resolved_root = output_root.resolve()
    allowed_dir = (resolved_root / normalized_subdir).resolve()
    if not allowed_dir.is_relative_to(resolved_root) or allowed_dir == resolved_root:
        return None
    resolved_candidate = candidate.resolve()
    if (
        not resolved_candidate.is_relative_to(allowed_dir)
        or resolved_candidate == allowed_dir
        or not resolved_candidate.is_file()
    ):
        return None
    return resolved_candidate
