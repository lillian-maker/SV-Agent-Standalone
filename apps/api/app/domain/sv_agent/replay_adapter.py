"""Pure replay adapter converting SV-Agent runtime events to Soul matter-event-replay v1.2."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from app.domain.common.canonical import (
    CanonicalJsonVersion,
    canonical_json,
    verify_canonical_digest,
)
from app.domain.sv_agent.runtime_records import (
    DecisionEventType,
    ReplayEntry,
    TaskEventType,
    ToolRunEventType,
)

MATTER_REF_RE = re.compile(r"^#?([A-Z]{1,4}-\d{1,6})$")
WORK_ORDER_REF_RE = re.compile(r"^#?WO-\d{1,6}$")
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")

CORE_EVENT_TYPES: frozenset[str] = frozenset(
    {
        "matter-created",
        "revision-entered",
        "clarification-requested",
        "decision-recorded",
        "session-op-recorded",
        "decision-revoked",
        "attempt-started",
        "attempt-failed",
        "attempt-succeeded",
        "attempt-dispatch-unknown",
        "revision-reconfirmed",
        "artifact-recorded",
        "receipt-recorded",
        "matter-outcome-reviewed",
        "matter-stopped",
    }
)

GOVERNANCE_EVENT_TYPES: frozenset[str] = frozenset(
    {
        "case-stage-transitioned",
        "runtime-gate-7d-evaluated",
        "independent-review-completed",
        "risk-acceptance-signed",
        "external-side-effect-committed",
        "compensation-or-rollback-recorded",
        "authority-revoked-or-halted",
        "settlement-reconciled",
        "competency-evidence-appended",
    }
)

# Exhaustive mapping for all 17 internal event types.
EVENT_TYPE_LAYER_MAP: dict[str, tuple[str, str]] = {
    TaskEventType.TASK_CREATED.value: ("matter_core", "matter-created"),
    TaskEventType.TASK_REVISED.value: ("matter_core", "revision-entered"),
    TaskEventType.RUN_CREATED.value: ("case_and_governance", "case-stage-transitioned"),
    TaskEventType.REPLICATION_AXIS_SELECTED.value: ("matter_core", "session-op-recorded"),
    TaskEventType.RUN_PLAN_RECORDED.value: ("case_and_governance", "case-stage-transitioned"),
    TaskEventType.ARTIFACT_RECORDED.value: ("matter_core", "artifact-recorded"),
    TaskEventType.RUNTIME_LINEAGE_VERIFIED.value: ("matter_core", "receipt-recorded"),
    TaskEventType.APPROVAL_REQUESTED.value: ("matter_core", "clarification-requested"),
    TaskEventType.RUN_STATE_TRANSITIONED.value: ("case_and_governance", "case-stage-transitioned"),
    ToolRunEventType.CREATED.value: ("matter_core", "session-op-recorded"),
    ToolRunEventType.STARTED.value: ("matter_core", "attempt-started"),
    ToolRunEventType.COMPLETED.value: ("matter_core", "attempt-succeeded"),
    ToolRunEventType.FAILED.value: ("matter_core", "attempt-failed"),
    ToolRunEventType.UNAVAILABLE.value: ("matter_core", "attempt-failed"),
    ToolRunEventType.EFFECT_UNKNOWN.value: ("matter_core", "attempt-dispatch-unknown"),
    ToolRunEventType.TECHNICAL_JOB_LINKED.value: (
        "case_and_governance",
        "external-side-effect-committed",
    ),
    DecisionEventType.HUMAN_DECISION_RECORDED.value: ("matter_core", "decision-recorded"),
}

# Events SV-Agent cannot natively emit yet (projected only when real evidence exists).
UNPRODUCED_NATIVE_EVENTS: frozenset[str] = frozenset(
    {
        "matter-outcome-reviewed",
        "revision-reconfirmed",
        "runtime-gate-7d-evaluated",
        "risk-acceptance-signed",
        "settlement-reconciled",
        "competency-evidence-appended",
    }
)


@dataclass(frozen=True, slots=True)
class SourceEventMetadata:
    entry: ReplayEntry
    occurred_at: datetime
    initiated_by_ref: str
    executed_by_ref: str


@dataclass(frozen=True, slots=True)
class ReplayValidationResult:
    status: str  # "passed" | "failed"
    error_code: str | None
    stream_length: int
    digest_verified: bool
    canonical_bytes_verified: bool


def derive_matter_ref(task_id: UUID) -> str:
    """Derive a deterministic redacted short code matching ^#?([A-Z]{1,4}-\\d{1,6})$."""
    number = (int.from_bytes(task_id.bytes[:4], "big") % 999999) + 1
    return f"M-{number}"


def derive_work_order_ref(run_id: UUID | None) -> str:
    if run_id is None:
        return "WO-1"
    number = (int.from_bytes(run_id.bytes[:4], "big") % 999999) + 1
    return f"WO-{number}"


def _map_event_type_and_layer(entry: ReplayEntry) -> tuple[str, str]:
    raw_type = entry.event_type.value
    payload = entry.payload
    if raw_type == TaskEventType.RUN_STATE_TRANSITIONED.value:
        to_state = str(payload.get("to_state") or payload.get("state") or "").strip()
        if to_state in {"blocked", "awaiting_input"}:
            return ("matter_core", "clarification-requested")
        if to_state == "completed_with_limits":
            # RG-01: Never conflate delivery-with-limits as matter-outcome-reviewed / closed.
            return ("matter_core", "attempt-succeeded")
        if to_state == "failed":
            return ("matter_core", "attempt-failed")
        if to_state == "stopped":
            return ("matter_core", "matter-stopped")
        return ("case_and_governance", "case-stage-transitioned")
    if raw_type == DecisionEventType.HUMAN_DECISION_RECORDED.value:
        decision = str(payload.get("decision") or "").strip()
        if decision == "stop":
            return ("matter_core", "matter-stopped")
        return ("matter_core", "decision-recorded")
    return EVENT_TYPE_LAYER_MAP.get(raw_type, ("case_and_governance", "case-stage-transitioned"))


def _strict_payload_digest(payload: Mapping[str, Any]) -> str:
    encoded = canonical_json(dict(payload), version=CanonicalJsonVersion.STRICT_V2).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def compute_stream_digest(stream: Sequence[Mapping[str, Any]]) -> str:
    """Compute SHA-256 over concatenated strict canonical JSON bytes ordered by stream_version."""
    ordered = sorted(stream, key=lambda item: int(item["stream_version"]))
    hasher = hashlib.sha256()
    for envelope in ordered:
        hasher.update(
            canonical_json(dict(envelope), version=CanonicalJsonVersion.STRICT_V2).encode("utf-8")
        )
    return hasher.hexdigest()


def _format_utc_iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


def build_matter_export(
    *,
    task_id: UUID,
    export_id: UUID,
    events: Sequence[SourceEventMetadata],
    exported_at: datetime | None = None,
    revocation_events: Sequence[Mapping[str, Any]] = (),
    compensation_events: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Adapt one Task's non-contiguous event ledger into a MatterExport (stream_version 1..N)."""
    now = exported_at or datetime.now(UTC)
    matter_ref = derive_matter_ref(task_id)
    sorted_events = sorted(events, key=lambda item: item.entry.event_sequence)

    core_stream: list[dict[str, Any]] = []
    governance_annotations: list[dict[str, Any]] = []
    version = 1

    for meta in sorted_events:
        entry = meta.entry
        layer, mapped_type = _map_event_type_and_layer(entry)
        payload = dict(entry.payload)
        payload.update(
            {
                "type": mapped_type,
                "source_event_type": entry.event_type.value,
                "source_event_sequence": entry.event_sequence,
                "source_canonical_version": entry.canonical_version.value,
                "task_revision": entry.task_revision,
            }
        )
        if entry.run_id is not None:
            payload["case_ref"] = derive_work_order_ref(entry.run_id)
        if entry.event_type is ToolRunEventType.UNAVAILABLE:
            payload["reason"] = "unavailable"
        if entry.event_type is TaskEventType.RUN_STATE_TRANSITIONED:
            to_state = str(entry.payload.get("to_state") or entry.payload.get("state") or "")
            if to_state == "completed_with_limits":
                payload["matterOutcomeConcluded"] = False
                payload["caseCompleted"] = True

        if layer == "matter_core":
            envelope = {
                "stream_version": version,
                "event_id": str(entry.event_id),
                "event_type": mapped_type,
                "event_schema_version": 1,
                "occurred_at": _format_utc_iso(meta.occurred_at),
                "payload": payload,
                "payload_sha256": _strict_payload_digest(payload),
            }
            core_stream.append(envelope)
            version += 1
        else:
            governance_annotations.append(
                {
                    "event_id": str(entry.event_id),
                    "event_layer": layer,
                    "event_type": mapped_type,
                    "occurred_at": _format_utc_iso(meta.occurred_at),
                    "payload": payload,
                    "payload_sha256": _strict_payload_digest(payload),
                }
            )
            if entry.event_type is TaskEventType.RUN_CREATED:
                # Preserve contiguous core stream anchor without inventing outcome review.
                anchor_payload = {
                    "type": "session-op-recorded",
                    "op": "run-created",
                    "source_event_sequence": entry.event_sequence,
                    "source_event_type": entry.event_type.value,
                    "supersedes_run_id": entry.payload.get("supersedes_run_id"),
                }
                core_stream.append(
                    {
                        "stream_version": version,
                        "event_id": str(entry.event_id),
                        "event_type": "session-op-recorded",
                        "event_schema_version": 1,
                        "occurred_at": _format_utc_iso(meta.occurred_at),
                        "payload": anchor_payload,
                        "payload_sha256": _strict_payload_digest(anchor_payload),
                    }
                )
                version += 1

    # Optionally reflect real revocation / compensation evidence when supplied (never fabricated).
    for rev in revocation_events:
        rev_payload = {
            "type": "decision-revoked",
            "reason": str(rev.get("reason", "revoked")),
            "source": "desktop_token_revocations",
        }
        core_stream.append(
            {
                "stream_version": version,
                "event_id": str(rev["event_id"]),
                "event_type": "decision-revoked",
                "event_schema_version": 1,
                "occurred_at": _format_utc_iso(rev["occurred_at"]),
                "payload": rev_payload,
                "payload_sha256": _strict_payload_digest(rev_payload),
            }
        )
        version += 1
    for comp in compensation_events:
        governance_annotations.append(
            {
                "event_id": str(comp["event_id"]),
                "event_layer": "case_and_governance",
                "event_type": "compensation-or-rollback-recorded",
                "occurred_at": _format_utc_iso(comp["occurred_at"]),
                "payload": dict(comp.get("payload", {})),
                "payload_sha256": _strict_payload_digest(dict(comp.get("payload", {}))),
            }
        )

    # Guarantee non-empty schema-valid core stream only when events exist.
    stream_digest_val = compute_stream_digest(core_stream)
    validation = verify_matter_export_stream(
        matter_ref=matter_ref,
        stream=core_stream,
        declared_stream_digest=stream_digest_val,
    )
    export: dict[str, Any] = {
        "schema_version": "1.0",
        "export_id": str(export_id),
        "matter_ref": matter_ref,
        "exported_at": _format_utc_iso(now),
        "stream": core_stream,
        "stream_digest": {"algorithm": "sha256", "value": stream_digest_val},
        "observation_timer": {
            "state": "not-started",
            "started_at": None,
            "due_at": None,
            "closed_at": None,
            "window_days": 14,
        },
        "outcome_reviews": [],
        "replay_validation": {
            "status": validation.status,
            "error_code": validation.error_code,
            "stream_length": validation.stream_length,
            "digest_verified": validation.digest_verified,
            "canonical_bytes_verified": validation.canonical_bytes_verified,
            "replayed_at": _format_utc_iso(now),
        },
        "idempotency_key": {
            "scope": "matter-export-replay",
            "key": f"export-{export_id}",
        },
    }
    return export


def verify_matter_export_stream(
    *,
    matter_ref: str,
    stream: Sequence[Mapping[str, Any]],
    declared_stream_digest: str,
) -> ReplayValidationResult:
    """Verify contiguous 1..N versions, unique event_ids, strict payload_sha256, stream_digest."""
    if not MATTER_REF_RE.fullmatch(matter_ref):
        return ReplayValidationResult("failed", "matter-identity-mismatch", len(stream), False, False)
    if not stream:
        return ReplayValidationResult("failed", "invalid-envelope", 0, False, False)

    seen_ids: set[str] = set()
    for idx, envelope in enumerate(stream, start=1):
        version = envelope.get("stream_version")
        if version != idx:
            return ReplayValidationResult("failed", "stream-version-gap", len(stream), False, False)
        event_id = str(envelope.get("event_id", ""))
        if not event_id or event_id in seen_ids:
            return ReplayValidationResult("failed", "duplicate-event-id", len(stream), False, False)
        seen_ids.add(event_id)
        event_type = envelope.get("event_type")
        if event_type not in CORE_EVENT_TYPES and event_type not in GOVERNANCE_EVENT_TYPES:
            return ReplayValidationResult(
                "failed", "unsupported-event-type", len(stream), False, False
            )
        payload = envelope.get("payload")
        payload_sha = envelope.get("payload_sha256")
        if not isinstance(payload, Mapping) or not isinstance(payload_sha, str):
            return ReplayValidationResult("failed", "invalid-payload", len(stream), False, False)
        if not verify_canonical_digest(
            dict(payload), payload_sha, version=CanonicalJsonVersion.STRICT_V2
        ):
            return ReplayValidationResult(
                "failed", "non-canonical-payload", len(stream), False, False
            )

    expected_stream = compute_stream_digest(stream)
    if expected_stream != declared_stream_digest:
        return ReplayValidationResult("failed", "non-canonical-payload", len(stream), False, True)
    return ReplayValidationResult("passed", None, len(stream), True, True)


def evaluate_gate_replay_bundle(
    bundle: Mapping[str, Any],
    *,
    semantic_violation: Mapping[str, Any] | None = None,
) -> tuple[str, str | None]:
    """Evaluate RG-01..07 / RT-01..05 replay semantics, returning (status, blocking_error_code)."""
    gate_id = str(bundle.get("gate_id", ""))
    violation = semantic_violation or {}

    if gate_id == "RG-01":
        if violation.get("caseCompletedClaimedAsMatterOutcomeWithoutReview") is True:
            return ("blocked", "work-order-conflated-as-matter-outcome")
    elif gate_id == "RG-02":
        gate7d = violation.get("runtime_gate_7d") or bundle.get("runtime_gate_7d") or {}
        all_green = isinstance(gate7d, Mapping) and all(
            gate7d.get(k) is True
            for k in (
                "mounted",
                "observed",
                "enabled",
                "approved",
                "compatible",
                "authorized",
                "available",
            )
        )
        if violation.get("dispatchedAnyway") is True or not all_green:
            return ("blocked", "gate-run-7d-unmet-dispatch")
    elif gate_id == "RG-03":
        producer = violation.get("producerId")
        reviewer = violation.get("reviewerId")
        if producer is not None and reviewer is not None and producer == reviewer:
            return ("blocked", "self-review-forbidden")
        for evt in bundle.get("events", ()):
            if evt.get("event_type") == "independent-review-completed":
                p = evt.get("payload", {})
                if p.get("producerId") and p.get("producerId") == p.get("reviewerId"):
                    return ("blocked", "self-review-forbidden")
    elif gate_id == "RG-04":
        if (
            violation.get("reconciledFirst") is False
            and violation.get("retriedWithNewIdempotencyKey") is True
        ):
            return ("blocked", "unreconciled-unknown-timeout-retry")
        if violation.get("missingCompensationTrail") is True:
            return ("blocked", "missing-compensation-or-rollback-trail")
    elif gate_id == "RG-05":
        if int(violation.get("postRevocationDispatches", 0)) > 0:
            return ("blocked", "post-revocation-execution-forbidden")
        for evt in bundle.get("events", ()):
            if (
                evt.get("event_type") == "authority-revoked-or-halted"
                and int(evt.get("payload", {}).get("postRevocationDispatches", 0)) > 0
            ):
                return ("blocked", "post-revocation-execution-forbidden")
    elif gate_id == "RG-06":
        if violation.get("dualFactsSeparated") is False:
            return ("blocked", "stop-and-quota-release-conflated")
        for evt in bundle.get("events", ()):
            if (
                evt.get("event_type") == "settlement-reconciled"
                and evt.get("payload", {}).get("dualFactsSeparated") is False
            ):
                return ("blocked", "stop-and-quota-release-conflated")
    elif gate_id == "RG-07" and violation.get("canonicalDigestTampered") is True:
        return ("blocked", "non-canonical-payload")

    return ("passed", None)
