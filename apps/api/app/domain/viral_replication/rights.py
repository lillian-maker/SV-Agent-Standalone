"""Versioned reference-video rights declaration policy constants and validation (B7 / Q-C1)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

CURRENT_RIGHTS_POLICY_VERSION = "vr-rights-v1"

# Centralized rights policy wording registry (pending owner/legal approval).
# Changing wording in the future MUST append a new version rather than mutating v1;
# frozen contracts keep their original policy_version permanently.
RIGHTS_POLICY_VERSIONS: dict[str, dict[str, str]] = {
    "vr-rights-v1": {
        "status": "pending_owner_approval",
        "scope": "analysis_only",
        "text_zh": (
            "我确认已合法持有或获授权上传本参考视频，仅用于提取视频结构与节奏特征进行分析，"
            "不用于复制其画面、音频、配乐、人物肖像、商标、品牌标识或原始文案。"
            "我理解系统不会迁移原视频素材，且上传文件将仅保留有限周期后自动删除。"
        ),
    }
}


class RightsDeclarationError(ValueError):
    code = "REFERENCE_RIGHTS_REQUIRED"


@dataclass(frozen=True, slots=True)
class RightsDeclaration:
    accepted: bool
    policy_version: str
    scope: str
    reference_upload_id: UUID
    reference_sha256: str
    declared_by_user_id: str | None
    declared_at: datetime

    def to_dict(self) -> dict[str, Any]:
        return {
            "accepted": self.accepted,
            "policy_version": self.policy_version,
            "scope": self.scope,
            "reference_upload_id": str(self.reference_upload_id),
            "reference_sha256": self.reference_sha256,
            "declared_by_user_id": self.declared_by_user_id,
            "declared_at": self.declared_at.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        }


def validate_rights_declaration(
    *,
    accepted: bool,
    policy_version: str,
    scope: str = "analysis_only",
    reference_upload_id: UUID,
    reference_sha256: str,
    declared_by_user_id: str | None,
    now: datetime | None = None,
) -> RightsDeclaration:
    if accepted is not True:
        raise RightsDeclarationError("Rights declaration must be explicitly accepted.")
    cleaned_ver = policy_version.strip()
    if cleaned_ver not in RIGHTS_POLICY_VERSIONS:
        raise RightsDeclarationError(f"Unsupported rights policy version: {policy_version!r}.")
    if scope != "analysis_only":
        raise RightsDeclarationError("Rights declaration scope must be 'analysis_only'.")
    return RightsDeclaration(
        accepted=True,
        policy_version=cleaned_ver,
        scope="analysis_only",
        reference_upload_id=reference_upload_id,
        reference_sha256=reference_sha256.lower(),
        declared_by_user_id=declared_by_user_id,
        declared_at=now or datetime.now(UTC),
    )


def parse_persisted_rights_declaration(raw: dict[str, Any] | None) -> RightsDeclaration | None:
    if not raw or not isinstance(raw, dict):
        return None
    if raw.get("accepted") is not True:
        return None
    try:
        return RightsDeclaration(
            accepted=True,
            policy_version=str(raw["policy_version"]),
            scope=str(raw.get("scope") or "analysis_only"),
            reference_upload_id=UUID(str(raw["reference_upload_id"])),
            reference_sha256=str(raw["reference_sha256"]).lower(),
            declared_by_user_id=(
                str(raw["declared_by_user_id"])
                if raw.get("declared_by_user_id") is not None
                else None
            ),
            declared_at=datetime.fromisoformat(str(raw["declared_at"])),
        )
    except (KeyError, ValueError, TypeError):
        return None
