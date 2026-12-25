from __future__ import annotations

import re

from app.domain.identity.errors import IdentityAuthError

_SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:[-+][0-9A-Za-z.-]+)?$")
_EPOCH_RE = re.compile(r"^(\d+)\.(\d+)$")


def _parse_semver(raw: str) -> tuple[int, int, int] | None:
    match = _SEMVER_RE.fullmatch(raw.strip())
    if not match:
        return None
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def _parse_epoch(raw: str) -> tuple[int, int] | None:
    match = _EPOCH_RE.fullmatch(raw.strip())
    if not match:
        return None
    return (int(match.group(1)), int(match.group(2)))


def validate_client_version_headers(
    desktop_version: str | None,
    contract_epoch: str | None,
    *,
    min_desktop_version: str,
    min_contract_epoch: str,
) -> None:
    """Enforce compatibility matrix version floors (426 Upgrade Required)."""
    if desktop_version is not None and desktop_version.strip():
        parsed_ver = _parse_semver(desktop_version)
        floor_ver = _parse_semver(min_desktop_version)
        if parsed_ver is None or floor_ver is None:
            raise IdentityAuthError(
                status=400,
                code="desktop-request-invalid",
                title="Invalid version header",
                detail="X-Sage-Desktop-Version must be a valid semver string.",
            )
        if parsed_ver < floor_ver:
            raise IdentityAuthError(
                status=426,
                code="HOST_VERSION_UNSUPPORTED",
                title="Host version unsupported",
                detail=f"Desktop version must be >= {min_desktop_version}.",
            )

    if contract_epoch is not None and contract_epoch.strip():
        parsed_epoch = _parse_epoch(contract_epoch)
        floor_epoch = _parse_epoch(min_contract_epoch)
        if parsed_epoch is None or floor_epoch is None:
            raise IdentityAuthError(
                status=400,
                code="desktop-request-invalid",
                title="Invalid contract epoch header",
                detail="X-Sage-Contract-Epoch must match major.minor format.",
            )
        if parsed_epoch < floor_epoch:
            raise IdentityAuthError(
                status=426,
                code="UPGRADE_REQUIRED",
                title="Upgrade required",
                detail=f"Contract epoch must be >= {min_contract_epoch}.",
            )
