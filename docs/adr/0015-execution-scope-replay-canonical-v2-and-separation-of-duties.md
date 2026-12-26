# 0015: 6-Dimension Execution Scope, Replay Adapter, Canonical JSON v2, and Separation of Duties

- Status: Accepted (2026-12-26)
- Milestone: M2-6 (`TODO-P1-16` / `TECH-017`, `TODO-P2-04` / `TECH-023`)
- Contracts: `sage-operating-scope-v1` (1.4), `sage-matter-event-replay-v1` (1.2), `sage-governance-signoff-v1`

## Context

Prior to M2-6:
1. `TaskBrief` and `PromotionValue` were constrained to legacy scalar defaults (`US`, `tiktok_shop`, `USD`, `America/Los_Angeles`) and coarse platforms (`tiktok`, `other`), lacking the 6-dimension `StoreExecutionScope` (`brand × market × channel × product × period × campaign`).
2. `canonical.py` unconditionally called `.strip()` on dictionary keys and string values without recording a digest version.
3. `RunState.FAILED` allowed outgoing transitions (`planning` / `stopped`) instead of acting as a technical terminal state with a replacement-run lineage pointer.
4. No read adapter existed to project the non-contiguous global SV-Agent event sequence into Soul's contiguous `1..N` `MatterExport` envelope with `stream_digest`.
5. No immutable ledger existed for three-way separation-of-duties (`submitted_by != verified_by != decided_by`), and `video_projects` / `HumanApproval` did not uniformly block self-review.

## Approved Decisions (Design Gate §8: 1–7 = A + Coordinator Constraints)

1. **Scope**: Implement `StoreExecutionScope`, replay adapter, canonical versioning, `PromotionValue` unlock, and three-way SoD ledger. Defer full `AccessPlan`/`AccessReceipt` state machine and `D-83` diagnostic bundles to later milestones.
2. **Standalone Backfill**: Historical `sv_task_revisions` rows are NOT backfilled inside Alembic migration `0028_scope_canonical_signoff`. Instead, `tools/ops/backfill_task_operating_scope.py` runs separately (`--dry-run` then `--execute`), recording every execution in the immutable `scope_backfill_audit_runs` table. Unmappable rows become `needs_manual_scope`, which blocks initiating **new** executions without affecting in-flight `Run`s or historical reads.
3. **Terminal `failed` + Single Retry**: `RunState.FAILED` is terminal (enforced in both domain and `rem_guard_sv_run_head` PG trigger — even `updated_at`-only updates are rejected). Recovery creates at most one replacement `draft` `Run` referencing `supersedes_run_id`, guarded by advisory lock, `FOR UPDATE`, and partial unique index `uq_sv_runs_supersedes_run_id`. `rem_guard_sv_task_head` permits updating `active_run_id` (and `updated_at`) without bumping `current_revision` only when every other column on `sv_tasks` is unchanged (tightened in `0029_tighten_sv_task_head_guard` via `to_jsonb(NEW) - 'active_run_id' - 'updated_at'`).
4. **Canonical JSON Versioning**: `canonical_version` (`legacy_strip_v1` | `strict_v2`) is persisted on all 10 digest-bearing tables. New writes use `strict_v2` (verbatim keys/values, `allow_nan=False`). Historical digests and idempotency receipts (`sv_command_receipts`) verify strictly under their row's stored version — never cross-version false conflicts.
5. **Replay Adapter**: Pure read projection (`GET /api/v1/tasks/{task_id}/matter-replay`) exhaustively maps all 17 internal event types onto Soul layers/types with contiguous `1..N` `stream_version`, strict `payload_sha256`, and `stream_digest`. `completed_with_limits` never emits `matter-outcome-reviewed` or `closed`.
6. **Promotion Unlock**: `PromotionValue` and PG `rem_promotion_value_is_valid` unlock ISO-3166-1 alpha-2 markets (forbidding raw `UK`/`EU`/`GLOBAL`), the 9-channel universe, ISO-4217 currencies (enforcing integer amounts for the 16 zero-minor-unit currencies per `D-87.7`), and IANA timezones.
7. **Anti-Forgery Three-Way & Two-Way SoD**:
   - `governance_signoff_records` is append-only (PG immutability trigger) and requires `submitted_by`, `verified_by`, and `decided_by` (derived from `AccountContext`) to be three pairwise distinct **active** M2-3 identity members in the current tenant (non-existent/inactive/cross-tenant → `422 SIGNOFF_ACTOR_INVALID`; duplicate → `409 SEPARATION_OF_DUTIES_VIOLATION`).
   - `video_projects` records `created_by_user_id` and blocks self-review (`409`), ignoring any free-text `payload.reviewer`.
   - `HumanApproval.decide` blocks producer/requester self-review (`409 SEPARATION_OF_DUTIES_VIOLATION`).
   - Cross-tenant reads on `governance/signoffs/{id}` and `tasks/{id}/matter-replay` return identical `404` responses as non-existent UUIDs.
