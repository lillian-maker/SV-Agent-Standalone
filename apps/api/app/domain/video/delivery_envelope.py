"""Pure domain projection for immutable video delivery envelopes (B5 / AD-7).

Note: ``app.domain.sv_agent.artifact_contracts.ArtifactEnvelope`` stays untouched
per ``sv_agent/AGENTS.md`` and ADR 0024. This module defines the external public
delivery envelope projection aligned with W0-2's comparison table.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from app.domain.video.context_pointers import EcosystemContextPointers

DELIVERY_ENVELOPE_SCHEMA_VER = "video-delivery-envelope.v1"
DELIVERY_STAGE_ID = "STG-05"
DELIVERY_PRODUCER_ROLE_LABEL = "视觉视频与素材生产"

UNKNOWN_FAKE_PROVIDER = "只用假供应商生成，尚未经过真实音视频供应商验证"
UNKNOWN_NO_HUMAN_REVIEW = "未经人工复核，当前仅基于自动化技术评审产出"
UNKNOWN_USER_ASSERTED_CLAIMS = "卖点来源是用户声明而非可信连接器"
UNKNOWN_UNVERIFIED_VISUAL_LIP_SYNC = "当前自动评审仅核验音画时长与转写时间轴对齐，尚未验证视觉唇形像素级同步质量"
UNKNOWN_UNVERIFIED_MULTILINGUAL_NATURALNESS = "目标语言配音与译文尚未经过母语者自然度与文化适配人工复核"
UNKNOWN_PRODUCT_HOLDING_STUB = "真人手持商品镜头当前仅以占位假实现闭环，真实物理交互保真度待验证"
UNKNOWN_USER_OPTED_OUT_VISIBLE_AI_BADGE = "用户已确认自行承担披露义务并关闭画面显式 AI 标识角标（隐式元数据仍保留）"

_FAKE_PROVIDER_TOKENS: tuple[str, ...] = ("fake", "deterministic", "mock", "stub", "local_test")
_DEFAULT_HASH_CHUNK_BYTES = 1024 * 1024

AcceptanceStatus = Literal["pending_review", "accepted", "rework_required", "rejected"]


@dataclass(frozen=True, slots=True)
class DeliveryEnvelope:
    """Immutable external delivery envelope projection for a passed final video."""

    artifact_id: str
    source_project_id: UUID
    case_id: str | None
    stage_id: str
    producer_role_label: str
    schema_ver: str
    version: int
    supersedes_artifact_id: str | None
    content_hash: str
    evidence_refs: tuple[str, ...]
    known_unknowns: tuple[str, ...]
    acceptance_status: AcceptanceStatus
    context_pointers: EcosystemContextPointers
    created_at: datetime
    ai_disclosure: dict[str, Any] | None = None

    def to_public_dict(self) -> dict[str, Any]:
        ts = self.created_at.astimezone(UTC) if self.created_at.tzinfo else self.created_at.replace(tzinfo=UTC)
        payload: dict[str, Any] = {
            "artifact_id": self.artifact_id,
            "source_project_id": str(self.source_project_id),
            "case_id": self.case_id,
            "stage_id": self.stage_id,
            "producer_role_label": self.producer_role_label,
            "schema_ver": self.schema_ver,
            "version": self.version,
            "supersedes_artifact_id": self.supersedes_artifact_id,
            "content_hash": self.content_hash,
            "evidence_refs": list(self.evidence_refs),
            "known_unknowns": list(self.known_unknowns),
            "acceptance_status": self.acceptance_status,
            "context_pointers": self.context_pointers.to_dict(),
            "created_at": ts.strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        if self.ai_disclosure is not None:
            payload["ai_disclosure"] = dict(self.ai_disclosure)
        return payload


def compute_file_sha256_streaming(
    path: Path,
    *,
    chunk_size: int = _DEFAULT_HASH_CHUNK_BYTES,
) -> str:
    """Compute SHA-256 hex digest of an actual media file by streaming fixed chunks."""
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")
    hasher = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest()


def is_fake_provider_name(provider_name: str) -> bool:
    lowered = provider_name.strip().lower()
    if not lowered:
        return True
    return any(token in lowered for token in _FAKE_PROVIDER_TOKENS)


def build_known_unknowns(
    *,
    provider_names: Sequence[str],
    has_human_review: bool,
    has_user_asserted_or_unverified_claims: bool,
    has_unverified_visual_lip_sync: bool = False,
    has_unverified_multilingual_naturalness: bool = False,
    has_product_holding_stub: bool = False,
    user_opted_out_visible_ai_badge: bool = False,
) -> tuple[str, ...]:
    """Compute ``known_unknowns`` strictly from factual project evidence (no constants)."""
    items: list[str] = []
    if not provider_names or any(is_fake_provider_name(name) for name in provider_names):
        items.append(UNKNOWN_FAKE_PROVIDER)
    if not has_human_review:
        items.append(UNKNOWN_NO_HUMAN_REVIEW)
    if has_user_asserted_or_unverified_claims:
        items.append(UNKNOWN_USER_ASSERTED_CLAIMS)
    if has_unverified_visual_lip_sync:
        items.append(UNKNOWN_UNVERIFIED_VISUAL_LIP_SYNC)
    if has_unverified_multilingual_naturalness:
        items.append(UNKNOWN_UNVERIFIED_MULTILINGUAL_NATURALNESS)
    if has_product_holding_stub:
        items.append(UNKNOWN_PRODUCT_HOLDING_STUB)
    if user_opted_out_visible_ai_badge:
        items.append(UNKNOWN_USER_OPTED_OUT_VISIBLE_AI_BADGE)
    return tuple(items)


def build_evidence_refs(
    *,
    project_id: str | UUID,
    fact_snapshot_id: str | UUID | None,
    human_review_recorded: bool,
) -> tuple[str, ...]:
    refs: list[str] = []
    if fact_snapshot_id is not None:
        refs.append(f"snapshot:{fact_snapshot_id}")
    refs.append(f"review:{project_id}")
    if human_review_recorded:
        refs.append(f"human_review:{project_id}")
    return tuple(refs)


def resolve_acceptance_status(
    human_review: Mapping[str, Any] | None,
) -> AcceptanceStatus:
    if not isinstance(human_review, Mapping):
        return "pending_review"
    decision = str(human_review.get("decision") or "").strip().lower()
    if decision in {"pass", "approved", "accept", "accepted"}:
        return "accepted"
    if decision in {"revise", "rework", "rework_required"}:
        return "rework_required"
    if decision in {"reject", "rejected"}:
        return "rejected"
    return "pending_review"
