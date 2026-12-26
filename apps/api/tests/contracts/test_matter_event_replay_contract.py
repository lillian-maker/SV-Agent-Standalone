from __future__ import annotations

import copy
import re
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from app.domain.common.canonical import CanonicalJsonVersion, canonical_digest
from app.domain.sv_agent.replay_adapter import (
    EVENT_TYPE_LAYER_MAP,
    SourceEventMetadata,
    build_matter_export,
    compute_stream_digest,
    evaluate_gate_replay_bundle,
    verify_matter_export_stream,
)
from app.domain.sv_agent.runtime_records import (
    DecisionEventType,
    EventStream,
    ReplayEntry,
    TaskEventType,
    ToolRunEventType,
)
from tests.contracts.loader import build_validator, load_contract_json, load_schema


def _matter_export_validator():
    schema = load_schema("docs/contracts/sage-matter-event-replay-v1.schema.json")
    return build_validator(schema)


def _apply_mutations(base: dict[str, Any], mutations: list[dict[str, Any]]) -> dict[str, Any]:
    doc = copy.deepcopy(base)
    for mutation in mutations:
        op = mutation["op"]
        path = mutation["path"]
        target: Any = doc
        for key in path[:-1]:
            target = target[key]
        leaf = path[-1]
        if op == "set":
            target[leaf] = copy.deepcopy(mutation["value"])
        elif op == "remove":
            if isinstance(target, dict):
                target.pop(leaf, None)
            else:
                del target[leaf]
        else:
            raise AssertionError(f"Unsupported mutation op: {op}")
    return doc


def test_all_matter_event_replay_fixtures_match_schema() -> None:
    fixtures = load_contract_json("docs/contracts/fixtures/matter-event-replay/contract.fixtures.json")
    schema = load_schema("docs/contracts/sage-matter-event-replay-v1.schema.json")
    matter_ref_pattern = schema["matter_ref_pattern"]
    validator = _matter_export_validator()

    for case in fixtures["matter_ref_cases"]:
        matched = bool(re.fullmatch(matter_ref_pattern, case["value"]))
        assert matched is case["valid"], f"matter_ref case mismatch: {case}"

    valid_by_id: dict[str, dict[str, Any]] = {}
    for item in fixtures["valid_exports"]:
        valid_by_id[item["id"]] = item["record"]
        errors = list(validator.iter_errors(item["record"]))
        assert errors == [], f"Valid fixture {item['id']} failed schema: {errors}"

    for invalid in fixtures["invalid_exports"]:
        mutated = _apply_mutations(valid_by_id[invalid["base"]], invalid["mutations"])
        errors = list(validator.iter_errors(mutated))
        assert errors, f"Invalid fixture {invalid['id']} unexpectedly passed schema"


def test_all_rg_and_rt_gate_replay_bundles() -> None:
    fixtures = load_contract_json("docs/contracts/fixtures/matter-event-replay/contract.fixtures.json")
    valid_bundles = fixtures["rg_gate_bundles"]["valid_gate_replays"]
    invalid_bundles = fixtures["rg_gate_bundles"]["invalid_gate_replays"]

    by_bundle_id = {b["bundle_id"]: b for b in valid_bundles}
    invalid_by_id = {b["id"]: b for b in invalid_bundles}

    assert len(valid_bundles) == 7
    assert len(invalid_bundles) == 7

    for bundle in valid_bundles:
        status, code = evaluate_gate_replay_bundle(bundle)
        assert (status, code) == ("passed", None), f"{bundle['bundle_id']} failed: {(status, code)}"

    for inv in invalid_bundles:
        base = by_bundle_id[inv["base_bundle_id"]]
        status, code = evaluate_gate_replay_bundle(base, semantic_violation=inv["semantic_violation"])
        assert status == "blocked", f"{inv['id']} was not blocked"
        assert code == inv["expected_blocking_code"], f"{inv['id']} wrong code: {code}"

    rt_gates = fixtures["rt_gate_bundles"]["gates"]
    assert {g["rt_id"] for g in rt_gates} == {"RT-01", "RT-02", "RT-03", "RT-04", "RT-05"}
    for gate in rt_gates:
        pos = by_bundle_id[gate["positive_bundle_id"]]
        assert evaluate_gate_replay_bundle(pos) == ("passed", None)
        neg = invalid_by_id[gate["negative_id"]]
        neg_base = by_bundle_id[neg["base_bundle_id"]]
        assert evaluate_gate_replay_bundle(
            neg_base, semantic_violation=neg["semantic_violation"]
        ) == ("blocked", gate["expected_blocking_code"])


def test_exhaustive_17_event_type_mapping_and_build_matter_export() -> None:
    all_internal = {
        *(e.value for e in TaskEventType),
        *(e.value for e in ToolRunEventType),
        *(e.value for e in DecisionEventType),
    }
    assert len(all_internal) == 17
    assert set(EVENT_TYPE_LAYER_MAP.keys()) == all_internal

    task_id = UUID("11111111-2222-3333-4444-555555555555")
    run_id = UUID("22222222-3333-4444-5555-666666666666")
    base_time = datetime(2026, 12, 26, 10, 0, tzinfo=UTC)

    def _meta(
        seq: int,
        stream: EventStream,
        event_type: TaskEventType | ToolRunEventType | DecisionEventType,
        payload: dict[str, Any],
        *,
        version: CanonicalJsonVersion = CanonicalJsonVersion.STRICT_V2,
        include_run: bool = True,
    ) -> SourceEventMetadata:
        entry = ReplayEntry(
            event_id=UUID(int=1000 + seq),
            event_sequence=seq,
            stream=stream,
            event_type=event_type,
            task_id=task_id,
            run_id=run_id if include_run else None,
            task_revision=1,
            run_revision=1 if include_run else None,
            payload=payload,
            payload_digest=canonical_digest(payload, version=version),
            canonical_version=version,
        )
        return SourceEventMetadata(
            entry=entry,
            occurred_at=base_time + timedelta(minutes=seq),
            initiated_by_ref="usr-1",
            executed_by_ref="worker-1",
        )

    # Deliberately non-contiguous global sequences (10, 25, 40, 55, 70)
    # including a terminal completed_with_limits transition.
    events = [
        _meta(10, EventStream.TASK, TaskEventType.TASK_CREATED, {"brief_digest": "a" * 64}, include_run=False),
        _meta(25, EventStream.TASK, TaskEventType.RUN_CREATED, {"run_id": str(run_id)}),
        _meta(40, EventStream.TOOL_RUN, ToolRunEventType.STARTED, {"tool_name": "read_facts"}),
        _meta(55, EventStream.TOOL_RUN, ToolRunEventType.COMPLETED, {"tool_name": "read_facts"}),
        _meta(
            70,
            EventStream.TASK,
            TaskEventType.RUN_STATE_TRANSITIONED,
            {"to_state": "completed_with_limits"},
        ),
        _meta(
            85,
            EventStream.DECISION,
            DecisionEventType.HUMAN_DECISION_RECORDED,
            {"decision": "approved"},
        ),
    ]

    export = build_matter_export(
        task_id=task_id,
        export_id=UUID("99999999-8888-7777-6666-555555555555"),
        events=events,
        exported_at=base_time + timedelta(hours=1),
    )

    validator = _matter_export_validator()
    assert list(validator.iter_errors(export)) == []

    stream = export["stream"]
    assert [item["stream_version"] for item in stream] == list(range(1, len(stream) + 1))
    assert export["stream_digest"]["value"] == compute_stream_digest(stream)
    assert export["replay_validation"]["status"] == "passed"
    assert export["replay_validation"]["digest_verified"] is True

    # completed_with_limits MUST NOT produce matter-outcome-reviewed or closed state.
    assert "matter-outcome-reviewed" not in {item["event_type"] for item in stream}
    assert export["outcome_reviews"] == []
    assert export["observation_timer"]["state"] != "closed"

    # Re-verify tampered digest is caught.
    check = verify_matter_export_stream(
        matter_ref=export["matter_ref"],
        stream=stream,
        declared_stream_digest="0" * 64,
    )
    assert check.status == "failed"
    assert check.error_code == "non-canonical-payload"
