# Development and Testing

## Toolchain

- Python 3.12 and uv 0.11.14
- Node 22.12–22.x and npm
- Docker Desktop / Docker Engine with Compose

The repository pins Python and npm dependencies in `apps/api/uv.lock` and `apps/web/package-lock.json`. Do not use `--force` or `--legacy-peer-deps` to hide compatibility problems.

## Local dependencies

```bash
rtk docker compose -f infra/docker-compose.yml up -d postgres redis
rtk uv run --project apps/api python -m alembic -c apps/api/alembic.ini upgrade head
```

Integration tests require a **separate disposable database** (create it once after
PostgreSQL is healthy, then run its migrations):

```bash
rtk docker compose -f infra/docker-compose.yml exec -T postgres createdb -U reverse_engineer_mode rem_test
rtk env REM_DATABASE_URL=postgresql+asyncpg://reverse_engineer_mode:local-development-only@localhost:55432/rem_test uv run --project apps/api python -m alembic -c apps/api/alembic.ini upgrade head
export TEST_DATABASE_URL=postgresql+asyncpg://reverse_engineer_mode:local-development-only@localhost:55432/rem_test
```

## Backend gates

```bash
rtk uv sync --project apps/api --python 3.12 --all-extras --frozen
rtk uv run --project apps/api ruff check apps/api migrations
rtk uv run --project apps/api python -m mypy apps/api/app
rtk env TEST_DATABASE_URL="$TEST_DATABASE_URL" uv run --project apps/api python -m pytest apps/api/tests -q
```

Tests use a real PostgreSQL transaction and dependency overrides; API tests do not mock repositories. Provider tests use HTTPX `MockTransport`, while worker tests prove transactional Job/Outbox creation, broker-failure recovery without a false terminal Job, bounded delivery backoff, dead-letter recovery, queued replay publication, duplicate-delivery suppression, outbox lease fencing, execution fencing, generating/validating redelivery recovery, transient-database retryability, terminal replay, fact-state TOCTOU closure, ordered fact selection, excluded-fact deny-set enforcement, fact-bound version rebind idempotency and Redis-result loss. Database tests also exercise immutable JobEvent/ImportAttempt/outbox intent triggers, the fact-rebind provenance constraint and URL-source reuse. API tests verify that timeline endpoints expose only bounded digests, not raw pages or source URLs.

The unit architecture gate parses every `app/ports/*.py` module and rejects imports from `app.adapters`, preserving the dependency direction without loading infrastructure.

Pattern compiler tests cover every pattern/language across the deterministic 15-second
3 phase/4 shot, 30-second 4 phase/6 shot and 45-second 5 phase/8 shot defaults;
they also prove persisted `p1.3a` definitions are never reinterpreted through the
current registry. Provider and validator tests separately cover the complete shot plan,
role, timing budget and speaking-rate constraints.

P1.3c tests additionally cover the closed audience profile set, prove that only frozen
server-owned creative copy changes, and exercise typed Promotion Fact creation/idempotency.
Promotion tests must use real PostgreSQL constraints, reject direct generic-fact bypasses and
recheck inactive promotions before provider execution, version save and storyboard approval.

Creative Comparison tests verify that both candidates share one current Fact observation, Product Truth eligibility stays separate from stored/live script validation, rejected or missing contract Facts remain explicit, unknown persisted draft fields fail closed, frozen-field differences block, and the GET performs no external filesystem or network I/O. Web tests verify one Projection GET, local-only lens switching, distinct error recovery and the absence of prototype fixtures or mutation controls.

## Viral Replication contract gates

The SV-Agent Batch 1 checks are standalone, deterministic contract checks. They do not
start an Agent runtime, persist PostgreSQL records, call model or media providers, render
video, publish content, or grant rights, commercial, deployment, or production approval.

```bash
rtk uv run --project apps/api python -m unittest tools.viral_replication.tests.test_artifact_contracts -v
rtk uv run --project apps/api python -m unittest tools.viral_replication_oracle.tests.test_oracle -v
rtk uv run --project apps/api python -m tools.viral_replication_oracle
rtk uv run --project apps/api ruff check tools/viral_replication tools/viral_replication_oracle
rtk uv run --project apps/api ruff format --check tools/viral_replication tools/viral_replication_oracle
rtk env MYPYPATH=apps/api uv run --project apps/api python -m mypy --explicit-package-bases tools/viral_replication tools/viral_replication_oracle
```

Interpret the output as three separate results:

1. Canonical artifact schema validation proves only that the Batch 1 typed artifacts,
   references, closed values, evidence boundaries, and cross-artifact invariants pass.
2. Fixture-shape validation proves only that committed synthetic oracle inputs are readable
   and structurally supported; it is not canonical artifact validation.
3. Workflow expectation and coverage validation proves only that each of the six synthetic
   mechanism routes returns the expected bounded disposition and stable finding codes.

A green result is not proof of durable Task/Run persistence, authorization, live source
quality, media integrity of a real asset, human approval, or end-to-end SV-Agent operation.

## SV-Agent domain kernel gates

SV-101 is a pure domain contract. Its tests cover the full Run transition matrix, Task Goal
Track separation, the closed Primary Mechanism / Creative Dimension partition, revision and
rehydration invariants, stable domain errors, and the infrastructure import boundary.

```bash
rtk uv run --project apps/api python -m pytest apps/api/tests/unit/domain/sv_agent -q
rtk uv run --project apps/api python -m pytest apps/api/tests/unit -q
rtk uv run --project apps/api ruff check apps/api/app/domain/sv_agent apps/api/tests/unit/domain/sv_agent
rtk uv run --project apps/api ruff format --check apps/api/app/domain/sv_agent apps/api/tests/unit/domain/sv_agent
rtk uv run --project apps/api python -m mypy apps/api/app/domain/sv_agent
```

A green result proves only the in-memory Task/Run contract and dependency boundary. It does
not prove PostgreSQL persistence, optimistic concurrency across processes, replay, ToolRun,
Human Approval authority, API behavior, worker recovery, deployment, or production acceptance.

## SV-Agent persistence and journal gates

SV-102 adds an isolated PostgreSQL namespace and an internal Task persistence seam. Routine
integration tests use the outer transaction fixture and leave no ledger rows behind:

```bash
rtk env TEST_DATABASE_URL=postgresql+asyncpg://reverse_engineer_mode:local-development-only@localhost:55432/rem_test uv run --project apps/api python -m pytest apps/api/tests/integration/sv_agent/test_task_journal.py apps/api/tests/integration/sv_agent/test_runtime_journal_schema.py -q
rtk uv run --project apps/api python -m pytest apps/api/tests/unit/domain/sv_agent -q
rtk uv run --project apps/api ruff check apps/api/app/domain/sv_agent apps/api/app/adapters/db/sv_agent_models.py apps/api/app/adapters/db/sv_agent_repository.py apps/api/tests/unit/domain/sv_agent apps/api/tests/integration/sv_agent migrations/versions/0012_sv_agent_persistence.py migrations/env.py
rtk uv run --project apps/api ruff format --check apps/api/app/domain/sv_agent apps/api/app/adapters/db/sv_agent_models.py apps/api/app/adapters/db/sv_agent_repository.py apps/api/tests/unit/domain/sv_agent apps/api/tests/integration/sv_agent migrations/versions/0012_sv_agent_persistence.py migrations/env.py
rtk uv run --project apps/api --all-extras python -m mypy apps/api/app/domain/sv_agent apps/api/app/adapters/db/sv_agent_models.py apps/api/app/adapters/db/sv_agent_repository.py
```

The three committed multi-connection tests cannot run inside the rollback fixture. Create a
new disposable database, migrate it, run only those files, then drop it:

```bash
rtk docker compose -f infra/docker-compose.yml exec -T postgres createdb -U reverse_engineer_mode rem_sv102_concurrency_check
rtk env REM_DATABASE_URL=postgresql+asyncpg://reverse_engineer_mode:local-development-only@localhost:55432/rem_sv102_concurrency_check uv run --project apps/api python -m alembic -c apps/api/alembic.ini upgrade head
rtk env SV_CONCURRENCY_TEST_DATABASE_URL=postgresql+asyncpg://reverse_engineer_mode:local-development-only@localhost:55432/rem_sv102_concurrency_check uv run --project apps/api python -m pytest apps/api/tests/integration/sv_agent/test_task_concurrency.py apps/api/tests/integration/sv_agent/test_approval_replay_concurrency.py -q
rtk docker compose -f infra/docker-compose.yml exec -T postgres dropdb -U reverse_engineer_mode rem_sv102_concurrency_check
```

A green concurrency result proves the local additive schema, Task CAS/idempotency, immutable
guards, read-only factual replay, and rejection of a lower sequence that commits after a visible
higher sequence by comparing the append-only replay snapshot's maximum sequence and visible event
count. It does not prove an authorized actor, Run/ToolRun or
Artifact writer, HumanApproval service, public API, planner, provider execution, deployment,
rights, commercial approval or production acceptance.

## SV-Agent read-tool registry gates

SV-103 adds six closed application-level read contracts and an internal ToolRun audit seam.
Run the contract, dependency, domain-state and real PostgreSQL behavior checks together:

```bash
rtk uv run --project apps/api python -m pytest apps/api/tests/unit/domain/sv_agent/test_tool_runs.py apps/api/tests/unit/test_sv_agent_read_tool_registry.py apps/api/tests/unit/test_sv_agent_tool_architecture.py -q
rtk env TEST_DATABASE_URL=postgresql+asyncpg://reverse_engineer_mode:local-development-only@localhost:55432/rem_test uv run --project apps/api python -m pytest apps/api/tests/integration/sv_agent/test_read_tool_execution.py -q
rtk uv run --project apps/api ruff check apps/api/app/domain/sv_agent apps/api/app/application/sv_agent/read_tools apps/api/app/application/job_reads.py apps/api/app/application/script_reads.py apps/api/app/application/storyboard_reads.py apps/api/app/ports/sv_agent_tool_journal.py apps/api/app/adapters/db/sv_agent_tool_run_repository.py apps/api/tests/unit/domain/sv_agent/test_tool_runs.py apps/api/tests/unit/test_sv_agent_read_tool_registry.py apps/api/tests/unit/test_sv_agent_tool_architecture.py apps/api/tests/integration/sv_agent/test_read_tool_execution.py
rtk uv run --project apps/api python -m mypy apps/api/app/domain/sv_agent apps/api/app/application/sv_agent/read_tools apps/api/app/application/job_reads.py apps/api/app/application/script_reads.py apps/api/app/application/storyboard_reads.py apps/api/app/ports/sv_agent_tool_journal.py apps/api/app/adapters/db/sv_agent_tool_run_repository.py
```

A green result proves the local closed registry, strict typed inputs/outputs, application
dependency boundary, bounded collection projections, ToolRun lifecycle/event journal,
revision/prior-state/attempt fencing, completed-result digests, all found read actions without
business-row mutation, safe Job error projection, and the distinction between completed
negative evidence and technical unavailability. It does not prove a public SV-Agent API,
verified identity/authorization, command-receipt replay, concurrent invocation deduplication,
planner/orchestrator, controlled write tools, HumanApproval, provider/media execution,
deployment, publication, rights, commercial approval, or production acceptance.

## SV-Agent pure planner and prerequisite gates

SV-104A/B adds only deterministic in-memory planning and prerequisite evaluation. Run the
closed RunPlan, route, guard, dependency and static checks together:

```bash
rtk uv run --project apps/api python -m pytest apps/api/tests/unit/domain/sv_agent/test_planning.py apps/api/tests/unit/test_sv_agent_orchestration.py apps/api/tests/unit/test_sv_agent_tool_architecture.py -q
rtk uv run --project apps/api python -m pytest apps/api/tests/unit/domain/sv_agent -q
rtk uv run --project apps/api ruff check apps/api/app/domain/sv_agent apps/api/app/application/sv_agent/orchestration.py apps/api/tests/unit/domain/sv_agent/test_planning.py apps/api/tests/unit/test_sv_agent_orchestration.py apps/api/tests/unit/test_sv_agent_tool_architecture.py
rtk uv run --project apps/api ruff format --check apps/api/app/domain/sv_agent apps/api/app/application/sv_agent/orchestration.py apps/api/tests/unit/domain/sv_agent/test_planning.py apps/api/tests/unit/test_sv_agent_orchestration.py apps/api/tests/unit/test_sv_agent_tool_architecture.py
rtk uv run --project apps/api python -m mypy apps/api/app/domain/sv_agent apps/api/app/application/sv_agent/orchestration.py
```

A green result proves the typed `sv-run-plan/v1` value, digest-bound static six-mechanism
catalog, explicit FactScope evidence, complete ApprovalRequest-handle matching, closed guard
evaluation, cross-scope/conflict rejection and computational repeatability. A
`VERIFIED_HUMAN` test value proves only the projection contract, not a trusted identity adapter. It
does not prove a RunPlan database writer, Run CAS, command-receipt resume, concurrent
exactly-once behavior, Tool dispatch, Human Approval authority, public API, deployment,
render, publication, rights, commercial approval or production acceptance.

## SV-Agent independent reviewer gate

SV-105 adds one pure next-gate review seam. Run its adversarial examples together with the
domain dependency guard and the complete SV-Agent domain suite:

```bash
rtk uv run --project apps/api python -m pytest apps/api/tests/unit/domain/sv_agent/test_reviewing.py apps/api/tests/unit/test_sv_agent_tool_architecture.py -q
rtk uv run --project apps/api python -m pytest apps/api/tests/unit/domain/sv_agent -q
rtk uv run --project apps/api ruff check apps/api/app/domain/sv_agent apps/api/tests/unit/domain/sv_agent apps/api/tests/unit/test_sv_agent_tool_architecture.py
rtk uv run --project apps/api ruff format --check apps/api/app/domain/sv_agent apps/api/tests/unit/domain/sv_agent apps/api/tests/unit/test_sv_agent_tool_architecture.py
rtk uv run --project apps/api python -m mypy apps/api/app/domain/sv_agent
```

A green result proves deterministic artifact digest/scope checks, actual single-variable
isolation, frozen-context protection, visible-surface deny-set enforcement, same-Snapshot and
same-Fact Product Truth binding, required versus optional evidence semantics, stable typed findings
and the absence of an ApprovalEvent output.
It proves only the in-memory next-gate decision. It does not prove full artifact schema
normalization, a durable orchestrator or reviewer record, Tool execution, state advancement,
Human Approval authority, a public API, deployment, media acceptance, publication, rights,
commercial approval or production acceptance.

## SV-Agent Task and Decision Inbox gates

SV-201 adds one bounded PostgreSQL read projection and the first read-only Native Shell route.
Run its current-head, approval-currentness, HTTP contract and browser authority-boundary checks:

```bash
rtk env TEST_DATABASE_URL=postgresql+asyncpg://reverse_engineer_mode:local-development-only@localhost:55432/rem_test uv run --project apps/api python -m pytest apps/api/tests/integration/sv_agent/test_task_inbox.py apps/api/tests/integration/api/test_sv_agent_tasks.py -q
rtk uv run --project apps/api python -m mypy apps/api/app/domain/sv_agent apps/api/app/application/sv_agent/task_inbox.py apps/api/app/api/routes/sv_agent.py apps/api/app/api/schemas/sv_agent.py
rtk uv run --project apps/api ruff check apps/api/app/application/sv_agent/task_inbox.py apps/api/app/api/routes/sv_agent.py apps/api/app/api/schemas/sv_agent.py apps/api/app/main.py apps/api/tests/integration/sv_agent/test_task_inbox.py apps/api/tests/integration/api/test_sv_agent_tasks.py
rtk uv run --project apps/api ruff format --check apps/api/app/application/sv_agent/task_inbox.py apps/api/app/api/routes/sv_agent.py apps/api/app/api/schemas/sv_agent.py apps/api/app/main.py apps/api/tests/integration/sv_agent/test_task_inbox.py apps/api/tests/integration/api/test_sv_agent_tasks.py
rtk npm --prefix apps/web test -- --run
rtk npm --prefix apps/web run lint
rtk npm --prefix apps/web run typecheck
rtk npm --prefix apps/web run build
```

A green result proves that the persisted Inbox is bounded to 100 current PostgreSQL Tasks,
verifies the current TaskBrief digest and active Run Task revision, uses unresolved ApprovalRequests
whose DecisionEvents match the complete digest-and-scope handle for the decision lane, keeps
lane/count/gate kinds in one statement snapshot, fails closed on two-way Approval/Run drift,
keeps business blockers separate from technical failures, exposes ordering reasons, and never
merges versioned browser-local drafts into authoritative state. Storage denial and corrupt local
drafts cannot prevent the authoritative Inbox from rendering. It proves only a read-only
projection and UI. It does not create or revise a Task, advance a Run, decide an ApprovalRequest,
invoke a Tool/provider, render, publish, deploy or establish rights, commercial or production
approval.

## SV-Agent New Task browser-brief gates

SV-202 adds a complete browser-local brief without adding a server mutation. Run its goal-track,
Product Snapshot conditionality, save/resume, storage-denial and corrupted-envelope checks:

```bash
rtk npm --prefix apps/web test -- --run src/routes/__tests__/new-task.test.tsx src/routes/__tests__/task-inbox.test.tsx
rtk npm --prefix apps/web run lint
rtk npm --prefix apps/web run typecheck
rtk npm --prefix apps/web run build
```

A green result proves that Brand Voice without product claims can omit Product Snapshot, Product
Replication retains the complete form and draft identity when reopened and saved again, and Brand
Voice product claims make Product Snapshot required. Explicit rights/child-safety acknowledgements
remain unresolved human gates. Malformed or oversized local storage can be replaced, denied storage
does not clear the form or report a false save, and custom-invalid input receives visible feedback
and focus. Request observation asserts that saving produces no HTTP mutation; only the read-only
Inbox `GET` occurs after navigation. It does not prove a PostgreSQL Task write, Product Snapshot
existence, reference retrieval, provider or Tool execution, Agent Run, Approval, Render, Publish,
deployment, rights, commercial or production acceptance.

## SV-Agent Mission Control gates

SV-203 adds a bounded PostgreSQL detail projection and a read-only Mission Control route. Run the
current-head, frontier-integrity, stage-semantics, HTTP and browser command-boundary checks:

```bash
rtk env TEST_DATABASE_URL=postgresql+asyncpg://reverse_engineer_mode:local-development-only@localhost:55432/rem_test uv run --project apps/api python -m pytest apps/api/tests/integration/sv_agent/test_mission_control.py apps/api/tests/integration/api/test_sv_agent_tasks.py -q
rtk uv run --project apps/api python -m mypy apps/api/app/domain/sv_agent apps/api/app/application/sv_agent/mission_control.py apps/api/app/api/routes/sv_agent.py apps/api/app/api/schemas/sv_agent.py
rtk uv run --project apps/api ruff check apps/api/app/application/sv_agent/mission_control.py apps/api/app/api/routes/sv_agent.py apps/api/app/api/schemas/sv_agent.py apps/api/app/main.py apps/api/tests/integration/sv_agent/test_mission_control.py apps/api/tests/integration/api/test_sv_agent_tasks.py
rtk uv run --project apps/api ruff format --check apps/api/app/application/sv_agent/mission_control.py apps/api/app/api/routes/sv_agent.py apps/api/app/api/schemas/sv_agent.py apps/api/app/main.py apps/api/tests/integration/sv_agent/test_mission_control.py apps/api/tests/integration/api/test_sv_agent_tasks.py
rtk npm --prefix apps/web test -- --run src/routes/__tests__/mission-control.test.tsx src/routes/__tests__/task-inbox.test.tsx
rtk npm --prefix apps/web test -- --run
rtk npm --prefix apps/web run lint
rtk npm --prefix apps/web run typecheck
rtk npm --prefix apps/web run build
```

A green result proves that Mission Control binds to the current Task/Run revision and TaskBrief
digest, rejects invalid or ambiguous Plan frontiers, accepts only shared-schema canonical Artifacts
with exact row-envelope binding, requires bounded digest-valid runtime lineage for a
current Artifact, preserves unknown stages, bounds ApprovalRequests and ToolRuns, and returns RFC
9457 errors without writing database rows. Browser tests prove that command composition produces
only an in-memory preview,
offers no approve/reject decision, disables receipt-less recovery, writes no storage and makes no
request beyond the detail `GET`. DecisionEvents must match the complete ApprovalRequest handle.
The gate does not prove a durable command compiler, public write route,
Tool/provider execution, HumanApproval service, deployment, rights, commercial or production
acceptance.

## SV-Agent Evidence and Artifact workspace gates

SV-204 adds one bounded PostgreSQL projection and a GET-only browser workspace. Run the canonical
graph, evidence-plane, HTTP and browser boundary checks:

```bash
rtk env TEST_DATABASE_URL=postgresql+asyncpg://reverse_engineer_mode:local-development-only@localhost:55432/rem_test uv run --project apps/api python -m pytest apps/api/tests/integration/sv_agent/test_evidence_artifact_workspace.py apps/api/tests/integration/api/test_sv_agent_tasks.py -q
rtk env TEST_DATABASE_URL=postgresql+asyncpg://reverse_engineer_mode:local-development-only@localhost:55432/rem_test uv run --project apps/api python -m pytest apps/api/tests/unit/domain/sv_agent apps/api/tests/integration/sv_agent apps/api/tests/integration/api/test_sv_agent_tasks.py --ignore=apps/api/tests/integration/sv_agent/test_task_concurrency.py --ignore=apps/api/tests/integration/sv_agent/test_approval_replay_concurrency.py -q
rtk uv run --project apps/api python -m pytest tools/viral_replication/tests/test_artifact_contracts.py -q
rtk uv run --project apps/api python -m mypy apps/api/app/domain/sv_agent apps/api/app/application/sv_agent/evidence_workspace.py apps/api/app/application/sv_agent/mission_control.py apps/api/app/application/sv_agent/task_inbox.py apps/api/app/api/routes/sv_agent.py apps/api/app/api/schemas/sv_agent.py
rtk uv run --project apps/api ruff check apps/api/app/domain/sv_agent/artifact_contracts.py apps/api/app/application/sv_agent/evidence_workspace.py apps/api/app/api/routes/sv_agent.py apps/api/app/api/schemas/sv_agent.py apps/api/tests/integration/sv_agent/test_evidence_artifact_workspace.py apps/api/tests/integration/api/test_sv_agent_tasks.py tools/viral_replication/artifact_contracts.py
rtk uv run --project apps/api ruff format --check apps/api/app/domain/sv_agent/artifact_contracts.py apps/api/app/application/sv_agent/evidence_workspace.py apps/api/app/api/routes/sv_agent.py apps/api/app/api/schemas/sv_agent.py apps/api/tests/integration/sv_agent/test_evidence_artifact_workspace.py apps/api/tests/integration/api/test_sv_agent_tasks.py tools/viral_replication/artifact_contracts.py
rtk npm --prefix apps/web test -- --run src/routes/__tests__/evidence-artifacts.test.tsx src/routes/__tests__/mission-control.test.tsx
rtk npm --prefix apps/web test -- --run
rtk npm --prefix apps/web run lint
rtk npm --prefix apps/web run typecheck
rtk npm --prefix apps/web run build
```

A green result proves that the workspace reads one current Task/active Run scope, uses the same
deployable canonical validator and content-digest semantics as the offline compatibility entrypoint,
projects a complete bounded DAG across persisted Run revisions, rejects whole-chain claim-scope,
selected/excluded-Fact, subject, digest, scope, ref, revision, cycle and runtime-lineage
drift, rechecks the head after Product Truth queries, and does not change business row counts.
Product Truth availability requires one current frontier, one exact Snapshot digest and selected
`confirmed`/`locked` Facts; `no_product_claims`, unavailable and quarantined remain distinct.
Browser tests prove that artifact-specific source, subject, inherited window, limitation and proof
details are expandable, raw refs are collapsed, four evidence planes do not become one score, and
recovery remains GET-only. The gate does not prove a D2 evidence
package binding, private Momcozy library state, a typed immutable Control/Variant pair,
HumanApproval, deployment, rights, commercial approval or production acceptance.

## SV-Agent Approval and Replay workspace gates

SV-205 adds one bounded PostgreSQL projection and a GET-only fifth screen. Run the approval-card,
cross-stream replay, HTTP safety and browser boundary checks:

```bash
rtk env TEST_DATABASE_URL=postgresql+asyncpg://reverse_engineer_mode:local-development-only@localhost:55432/rem_test uv run --project apps/api python -m pytest apps/api/tests/integration/sv_agent/test_approval_replay.py apps/api/tests/integration/api/test_sv_agent_tasks.py -q
rtk env TEST_DATABASE_URL=postgresql+asyncpg://reverse_engineer_mode:local-development-only@localhost:55432/rem_test uv run --project apps/api python -m pytest apps/api/tests/unit/domain/sv_agent apps/api/tests/integration/sv_agent apps/api/tests/integration/api/test_sv_agent_tasks.py -q
rtk uv run --project apps/api python -m mypy apps/api/app/domain/sv_agent apps/api/app/application/sv_agent/approval_replay.py apps/api/app/application/sv_agent/evidence_workspace.py apps/api/app/application/sv_agent/mission_control.py apps/api/app/application/sv_agent/task_inbox.py apps/api/app/api/routes/sv_agent.py apps/api/app/api/schemas/sv_agent.py
rtk uv run --project apps/api ruff check apps/api/app/application/sv_agent/approval_replay.py apps/api/app/api/routes/sv_agent.py apps/api/app/api/schemas/sv_agent.py apps/api/tests/integration/sv_agent/test_approval_replay.py apps/api/tests/integration/api/test_sv_agent_tasks.py
rtk uv run --project apps/api ruff format --check apps/api/app/application/sv_agent/approval_replay.py apps/api/app/api/routes/sv_agent.py apps/api/app/api/schemas/sv_agent.py apps/api/tests/integration/sv_agent/test_approval_replay.py apps/api/tests/integration/api/test_sv_agent_tasks.py
rtk npm --prefix apps/web test -- --run src/routes/__tests__/approval-replay.test.tsx src/routes/__tests__/mission-control.test.tsx src/routes/__tests__/evidence-artifacts.test.tsx
rtk npm --prefix apps/web test -- --run
rtk npm --prefix apps/web run lint
rtk npm --prefix apps/web run typecheck
rtk npm --prefix apps/web run build
```

A green result proves that ApprovalRequests remain version-bound, decisions use the closed
`approve|reject|request_evidence|stop` vocabulary, full request/Task/Run bindings are checked, and
Plan, ToolRun, Artifact, Approval and Decision facts retain the authoritative event-sequence order.
It also proves that visible data is pinned to one rechecked per-Task replay snapshot fingerprint
(maximum visible sequence plus visible event count), canonical
Artifact targets have exact identity/version/digest and scope bindings, stale/superseded or older
versions cannot appear current, and unknown external target types fail closed. It does not prove an
external Script/Storyboard target resolver or recomputation of a precondition aggregate whose source
payload is not persisted in this phase. A separate fresh-database concurrency gate above proves
that an out-of-order lower-sequence commit invalidates the projection.
The HTTP check proves no business rows change and 404/500/503 failures use stable Problem Details.
Browser checks prove the page offers no decision control, sends only GET, does not use browser
storage, and does not render raw payloads, digests, UUIDs, actor refs or rationale; expandable audit data is
limited to safe event type, sequence and Task/Run revisions. This gate does not prove a trusted human
actor, HumanApproval writer, durable orchestration, deployment, publication, commercial approval or
production acceptance.

## SV-Agent HumanApproval core gates

SV-301 currently covers only the internal canonical ReplicationContract decision core. Run its
routine PostgreSQL contract, type and style checks with:

```bash
rtk env TEST_DATABASE_URL=postgresql+asyncpg://reverse_engineer_mode:local-development-only@localhost:55432/rem_test uv run --project apps/api python -m pytest apps/api/tests/integration/sv_agent/test_human_approval.py -q
rtk uv run --project apps/api python -m mypy apps/api/app/application/sv_agent/human_approval.py
rtk uv run --project apps/api ruff check apps/api/app/application/sv_agent/human_approval.py apps/api/tests/integration/sv_agent/test_human_approval.py
rtk uv run --project apps/api ruff format --check apps/api/app/application/sv_agent/human_approval.py apps/api/tests/integration/sv_agent/test_human_approval.py
```

The four multi-connection cases must run against a newly created disposable database rather than
being counted as routine skips:

```bash
rtk docker compose -f infra/docker-compose.yml exec -T postgres createdb -U reverse_engineer_mode rem_sv301_concurrency_check
rtk env REM_DATABASE_URL=postgresql+asyncpg://reverse_engineer_mode:local-development-only@localhost:55432/rem_sv301_concurrency_check uv run --project apps/api python -m alembic -c apps/api/alembic.ini upgrade head
rtk env SV_CONCURRENCY_TEST_DATABASE_URL=postgresql+asyncpg://reverse_engineer_mode:local-development-only@localhost:55432/rem_sv301_concurrency_check uv run --project apps/api python -m pytest apps/api/tests/integration/sv_agent/test_human_approval.py -q -k concurrent
rtk docker compose -f infra/docker-compose.yml exec -T postgres dropdb -U reverse_engineer_mode rem_sv301_concurrency_check
```

A green focused gate proves exact handle/current-state checks, a required external authority
verifier, canonical Artifact validation, a server-recomputed Artifact-digest precondition,
request/decision journal binding and idempotent receipt replay. The concurrency gate additionally
proves one-decision convergence and that an Artifact insert which commits before the decision makes
the old request stale. The implementation uses a short PostgreSQL `SHARE` table lock because
`INSERT` takes a conflicting `ROW EXCLUSIVE` lock; keep the locked section free of provider calls,
network I/O and user waits. See the
[PostgreSQL explicit-locking matrix](https://www.postgresql.org/docs/current/explicit-locking.html).
These gates do not prove a trusted host verifier implementation, Storyboard target resolver, public
write route, durable orchestration, deployment, publication, commercial approval or production
acceptance.

`TEST_DATABASE_URL` must identify a disposable database, never the development or deployment database. Append-only ledger tests intentionally cannot clean rows by deleting them; use the fixture transaction rollback for routine tests and a one-off database for any multi-connection concurrency test.

Migration rollback is destructive. Verify it only against a newly created disposable database, never against the application database:

```bash
rtk docker compose -f infra/docker-compose.yml exec -T postgres createdb -U reverse_engineer_mode rem_migration_check
rtk env REM_DATABASE_URL=postgresql+asyncpg://reverse_engineer_mode:local-development-only@localhost:55432/rem_migration_check uv run --project apps/api python -m alembic -c apps/api/alembic.ini upgrade 0011_audience_promotion
rtk env REM_DATABASE_URL=postgresql+asyncpg://reverse_engineer_mode:local-development-only@localhost:55432/rem_migration_check uv run --project apps/api python -m alembic -c apps/api/alembic.ini upgrade head
rtk env REM_DATABASE_URL=postgresql+asyncpg://reverse_engineer_mode:local-development-only@localhost:55432/rem_migration_check uv run --project apps/api python -m alembic -c apps/api/alembic.ini downgrade 0011_audience_promotion
rtk env REM_DATABASE_URL=postgresql+asyncpg://reverse_engineer_mode:local-development-only@localhost:55432/rem_migration_check uv run --project apps/api python -m alembic -c apps/api/alembic.ini upgrade head
rtk docker compose -f infra/docker-compose.yml exec -T postgres dropdb -U reverse_engineer_mode rem_migration_check
```

## Frontend gates

```bash
rtk uv run --project apps/api python -m tools.ci.generate_openapi_types --check
rtk npm --prefix apps/web ci
rtk npm --prefix apps/web run lint
rtk npm --prefix apps/web run typecheck
rtk npm --prefix apps/web test -- --run
rtk npm --prefix apps/web run build
```

When backend request or response models change, regenerate `apps/web/src/api/generated/openapi.ts` offline (this does not require `/openapi.json` to be exposed at runtime and works even in production mode):

```bash
rtk uv run --project apps/api python -m tools.ci.generate_openapi_types
```

MSW replaces HTTP only. Tests render the real router, QueryClient, forms and resource states. The recovery cases must cover a `202` whose body is HTML or malformed JSON with a safe Job `Location`, plus a transport failure followed by a browser-session reload and exact idempotency-key/body replay. Fact-bound revision tests must assert the client only sends `fact_bindings` plus an idempotency key, never title, free copy or timeline fields. They must never assert or render a proxy response body. Polling tests cover terminal/dead-letter stop, hidden-page pause and bounded read backoff.

## Full stack and browser tests

```bash
rtk docker compose -f infra/docker-compose.yml up -d --build
rtk npm --prefix apps/web exec -- playwright install chromium
rtk npm --prefix apps/web run e2e
```

The success E2E creates and locks a fact, generates an acceptable script, opens the storyboard preflight, appends and approves an immutable zero-cost storyboard preview, appends a derived version, compares it and verifies both downloads. The failure E2E uses an ordinary locked guarantee claim to exercise the real prohibited-claim validator; no test-only production behavior is enabled. Compose includes an isolated outbox reconciler process; verify its logs and the Job timeline when testing broker recovery locally.

## Clean-room experiment evidence gates

The Oumomo clean-room outputs use standalone deterministic tools; they do not call the live site:

```bash
rtk uv run --project apps/api python -m unittest discover -s tools/oumomo_experiments/tests -v
rtk uv run --project apps/api ruff check tools
rtk uv run --project apps/api mypy --explicit-package-bases tools/oumomo_experiments
rtk uv run --project apps/api python outputs/oumomo-reverse-engineering/skills/oumomo-clean-room-experiment-runner/scripts/validate_evidence.py outputs/oumomo-reverse-engineering --max-spend 980
```

The evidence validator checks manifest fields, closed confidence/verdict enums, hash-only task identity, forbidden sensitive fields, credit arithmetic/continuity and the approved spend cap. It does not prove website availability, provider quality, deployment or production publication.

## Momcozy asset archive gates

The commercial media library is local and gitignored. Its acceptance is intentionally split into three distinct gates across two physically separated execution planes: public GitHub-hosted CI and the trusted local checkout.

### Public synthetic CI

GitHub-hosted CI runs only committed synthetic fixtures and production-tool static checks. It routes them into three named, fail-fast steps so a failing contract is visible without waiting for unrelated checks:

| Layer | Command surface | Step timeout | What the result means |
| --- | --- | --- | --- |
| 1 — contracts and static checks | `test_contracts`, Ruff, explicit-package Mypy | 3 minutes | Bundle structure, private-field rejection and production-tool static validity. |
| 2 — Aggregate Index contracts | `test_aggregate_index` | 5 minutes | Deterministic aggregate projection, release publication and failure-boundary contracts over synthetic fixtures. |
| 3 — Private Gate contracts | `test_private_gate` | 10 minutes | Synthetic fail-closed, double-fresh-compile and current-release consistency contracts; it is not a real-library Gate Receipt. |

The step timeouts are bounded operational ceilings, not performance SLAs. Layer 3 intentionally has the largest budget because its synthetic success path builds a 244-Bundle temporary library and exercises a baseline compile, an Aggregate Index CLI publish, and two fresh Private Gate compiles. Each step writes only its layer/scope/result to the GitHub job summary; detailed safe test output remains in the step log.

```bash
rtk uv run --project apps/api python -m unittest tools.momcozy_assets.tests.test_contracts -v
rtk uv run --project apps/api ruff check tools/momcozy_assets
rtk uv run --project apps/api python -m mypy --explicit-package-bases tools/momcozy_assets/aggregate_index.py tools/momcozy_assets/contracts.py tools/momcozy_assets/private_gate.py
rtk uv run --project apps/api python -m unittest tools.momcozy_assets.tests.test_aggregate_index -v
rtk uv run --project apps/api python -m unittest tools.momcozy_assets.tests.test_private_gate -v
```

This proves deterministic contracts and failure boundaries without mounting, caching or uploading the real ignored library. CI green is not evidence that the 244 real Bundles currently pass.

### Local private full-library gate

Validate the exact approved local root without printing private identifiers or copying media into tracked output:

```bash
rtk uv run --project apps/api python -m tools.momcozy_assets.validate outputs/momcozy-content-assets/<approved-scoped-root>
rtk uv run --project apps/api python -m tools.momcozy_assets.aggregate_index outputs/momcozy-content-assets/<approved-scoped-root>
rtk uv run --project apps/api python -m tools.momcozy_assets.private_gate outputs/momcozy-content-assets/<approved-scoped-root>
```

A valid Asset Bundle proves structure, hashes and sensitive-field boundaries. It does not prove per-file brand approval or publication readiness. Aggregate acceptance additionally requires the exact scope marker, closed source schemas, no duplicate structured identity, safe closed-value projection and identical pre/post source-content digests. It must reconcile 244 Bundle entries, 244 unique Bundle refs, 0 quarantined records, 235 `1K` image and 9 `480P` video resolutions, 244 timezone-aware observed timestamps, Batch metadata 235/244, Channel 12/244 and Concept Group 198/244; its QA disposition baseline is 36 `approved`, 198 `hold`, 2 `rejected`, 8 `revision_needed`. Commercial Approval remains unavailable for all 244 records, so the Index is `partial`. Re-running unchanged input must produce an identical canonical `aggregate-index-current.json` and byte-identical release JSON/Markdown. The Private Gate additionally binds the fixed baseline to the full `projection_digest`, validates release schema/internal digest/rendering, reads through owned non-writable directory descriptors and rereads the current release after its second fresh compile. `blocked`, stale, corrupt or failed validation must preserve the previous current manifest. Public CI uses only the committed synthetic tests; the real ignored library is a local/private acceptance surface.

### Local scheduled validation

The local automation may invoke only `private_gate` against the approved ignored root and report its bounded success line or stable failure code. It must not publish, repair, delete, update the baseline, expose paths/identifiers/hashes, or upload artifacts. An automation success is a Gate Receipt for that run only; it is not deployment, runtime, production or Commercial Approval evidence.

## Documentation and capability graph gates

After moving long-lived files or changing architecture relationships:

1. Run a full Understand-Anything scan and graph review in Chinese.
2. Confirm `meta.json`, `scan-result.json` and the final graph describe the same file set.
3. Reject duplicate nodes, dangling edge/layer/tour references and file-level nodes missing from layers.
4. Search for stale moved paths and validate Markdown/HTML links.
5. Run `rtk git diff --check`.
6. For external performance evidence, require source URL, subject, observation window, displayed precision, missing-versus-zero semantics and a claim-safety disposition; never validate it by graph presence alone.

Track only `.ua/knowledge-graph.json`, `.ua/fingerprints.json`, `.ua/meta.json`, `.ua/config.json` and `.ua/.understandignore`. The fingerprint baseline must match the scanned source set before `meta.json` is considered fresh. Intermediate, temp and delayed-trash directories are reproducible and ignored.

## Troubleshooting

- `DEPENDENCY_UNAVAILABLE`: inspect PostgreSQL health and `REM_DATABASE_URL`.
- Job remains queued: inspect the worker and Redis, then query the Job API; do not infer state from Redis alone. If its latest event is `dispatch_dead_lettered`, do not replay it from an HTTP client. A deployment operator may run `python -m app.worker.reconciler retry-dead-letter --tenant-id <uuid> --job-id <uuid> --confirm DEAD_LETTER_RETRY` (or `--project-id <uuid>` for a dead-lettered `video_project_outbox_events` dispatch) in the reconciler environment.
- `POST /api/v1/video-generations` returns `410 Gone` (`VIDEO_GENERATIONS_RETIRED`); use `POST /api/v1/video-projects` with `scene_key='fast_mode'` instead. The three `GET` routes remain available for historical records.
- URL import blocked: use manual input. Do not weaken SSRF validation for local/private hosts.
- uv-installed source contains binary/NUL data: run a full locked, no-cache reinstall: `rtk uv sync --project apps/api --python 3.12 --all-extras --reinstall --no-cache`.

## Provider credential gates

The settings UI stores provider keys in `provider_credentials` after Fernet encryption. Run the focused gates:

```bash
rtk uv run --project apps/api python -m pytest apps/api/tests/unit/providers/test_credential_cipher.py -q
rtk env TEST_DATABASE_URL=postgresql+asyncpg://reverse_engineer_mode:local-development-only@localhost:55432/rem_test uv run --project apps/api python -m pytest apps/api/tests/integration/api/test_provider_settings.py -q
rtk npm --prefix apps/web test -- --run src/routes/__tests__/settings-providers.test.tsx
```

The integration gate needs migrations `0013_provider_credentials`, `0017_tencent_mps_provider`, `0018_tencent_vod_aigc_provider` and multi-tenant migrations `0022`–`0024`. It proves masking, ciphertext storage, key preservation on update, environment fallback, tenant isolation and Desktop Bearer / optional break-glass write-token enforcement. It does not prove a live provider call, video generation, deployment or production acceptance.

## Video generation gates

The TokenHub text-to-video runtime is covered by unit tests that do not need PostgreSQL:

```bash
rtk uv run --project apps/api python -m pytest apps/api/tests/unit/video apps/api/tests/unit/media apps/api/tests/unit/providers/test_tokenhub_video.py apps/api/tests/unit/providers/test_fallback_video.py -q
```

The real media probe test generates a one-second MP4 with ffmpeg and is skipped when ffmpeg or ffprobe is missing. The API and worker images install ffmpeg explicitly.

PostgreSQL integration tests for the head, append-only events, idempotency and artifact download:

```bash
rtk env TEST_DATABASE_URL=postgresql+asyncpg://reverse_engineer_mode:local-development-only@localhost:55432/rem_test uv run --project apps/api python -m pytest apps/api/tests/integration/test_video_generation_repository.py apps/api/tests/integration/api/test_video_generations.py -q
```

These verify historical read-only endpoints from migrations `0014_video_generations` and `0015_video_generation_inputs` (`POST /api/v1/video-generations` is retired with `410 Gone` per `ADR 0011`; active creation uses `POST /api/v1/video-projects`). A green unit suite does not prove the PostgreSQL runtime, the Celery dispatch, the worker or the real provider.

One controlled paid smoke:

```bash
export REM_TOKENHUB_API_KEY=...
rtk uv run --project apps/api python tools/video_smoke/run.py \
  --model pixverse-video-c1 --prompt "A white baby bottle on a clean kitchen counter" \
  --duration 1 --resolution 360p --aspect-ratio 9:16 --confirm-paid
```

First-frame image smoke:

```bash
rtk uv run --project apps/api python tools/video_smoke/run.py   --model pixverse-video-c1 --prompt "The product rotates slowly"   --duration 1 --resolution 360p   --first-frame <path/to/first-frame.png>   --confirm-paid
```

Motion control requires a public HTTPS motion video and an authorized subject image:

```bash
rtk uv run --project apps/api python tools/video_smoke/run.py   --model kling-video-motion-control-v3.0 --prompt "Keep the subject steady"   --duration 5 --resolution 720p   --first-frame path/to/character.png   --motion-video https://your-controlled-host/motion.mp4   --confirm-paid
```

The tool prints the local artifact path, SHA-256 and ffprobe fields. It never prints the provider output URL or the API key. A provider `succeeded` state is not content, rights or publication approval.

Image and TTS adapter gates:

```bash
rtk uv run --project apps/api python -m pytest apps/api/tests/unit/providers/test_tencent_vod_aigc_image.py apps/api/tests/unit/providers/test_tokenhub_image.py apps/api/tests/unit/providers/test_tencent_mps_tts.py -q
```

These are mock-transport tests. VOD AIGC uses `CreateAigcImageTask` + `DescribeTaskDetail` at `vod.tencentcloudapi.com`; its `OG:image2_high` 1024×1024 and 1440×2560 real smokes have passed, and the generated image has driven a real PixVerse first-frame clip. As of 2026-11-08 the TokenHub image route still returned `400 service ID does not exist` for `hy-image-v3.5-preview`, `seedream-image-v5.0-pro` and `hy-image-v3`; `vidu-image-q2` returned `402` until postpaid billing is enabled. The smoke entries for both TokenHub routes exist, but neither has passed a real call. TTS targets Tencent Cloud MPS `TextToSpeech` with TTS-L1 and TC3-HMAC-SHA256. The real smoke has passed with `tts-l1-v3` and `5mZxJZhSmJTjL7GoYfYI`, producing a 2.688-second MP3. `tts-l1-multilingual_v2` is rejected by the underlying `t2a-v2`, and `DescribeVoices` `s1_` system voices may belong to other engines; use a compatible voice ID and verify RPM/quota per account.

Smoke argument resolution is covered without a provider call:

```bash
rtk uv run --project apps/api python -m pytest apps/api/tests/unit/tools/test_video_smoke_config.py -q
```

One controlled paid VOD AIGC image smoke:

```bash
export REM_TENCENT_VOD_AIGC_SECRET='SubAppId:SecretId:SecretKey'
rtk uv run --project apps/api python tools/video_smoke/image.py \
  --model OG:image2_high \
  --prompt "A white baby bottle on a clean kitchen counter" \
  --size 1024x1792 --confirm-paid
```

One controlled paid TokenHub image smoke:

```bash
export TOKENHUB_API_KEY=...
rtk uv run --project apps/api python tools/video_smoke/image.py \
  --provider tokenhub \
  --model hy-image-v3.5-preview \
  --prompt "A white baby bottle on a clean kitchen counter" \
  --size 1024x1792 --confirm-paid
```

Read-only voice discovery and one controlled paid TTS smoke:

```bash
export REM_TENCENT_MPS_SECRET='SecretId:SecretKey'
rtk uv run --project apps/api python tools/video_smoke/tts.py --list-voices
export REM_TENCENT_MPS_VOICE_ID='5mZxJZhSmJTjL7GoYfYI'
rtk uv run --project apps/api python tools/video_smoke/tts.py \
  --model tts-l1-v3 \
  --text "A practical pouch for busy mornings." --confirm-paid
```

One controlled paid TokenHub TTS smoke. Pass the exact model and voice granted in the TokenHub console; the domestic endpoint may be unavailable, in which case use an international-site key:

```bash
export TOKENHUB_API_KEY=...
export TOKENHUB_TTS_VOICE_ID=...
rtk uv run --project apps/api python tools/video_smoke/tts.py \
  --provider tokenhub \
  --model <tokenhub-tts-model> \
  --text "A practical pouch for busy mornings." --confirm-paid
```

The executor `tts_audio` step has also passed with a 3.168-second MP3, and that audio was mixed with a real PixVerse clip into a 360×640, 1.03-second MP4 with an AAC track. The voiceover-only ffmpeg path is covered by `test_assembles_clips_with_voiceover_only`; the subtitle test still skips when libass is absent.

Media assembly gate:

```bash
rtk uv run --project apps/api python -m pytest apps/api/tests/unit/media/test_ffmpeg_assembler.py -q
```

The tests generate real clips with ffmpeg, compose them, and probe the result. The subtitle burn-in test is skipped when the local ffmpeg build lacks the `subtitles` filter (libass). The API/worker image copies static ffmpeg 7.1 and ffprobe from `mwader/static-ffmpeg`, which includes libass. A skipped subtitle test is not a pass for subtitle burn-in in that local build.

S1-S6 project orchestration gates:

```bash
rtk uv run --project apps/api python -m pytest apps/api/tests/unit/video/test_video_projects.py -q
rtk npm --prefix apps/web test -- --run src/routes/__tests__/video-projects.test.tsx src/routes/__tests__/video-project.test.tsx
```

PostgreSQL contract tests require migration `0016_video_projects`:

```bash
rtk env TEST_DATABASE_URL=postgresql+asyncpg://reverse_engineer_mode:local-development-only@localhost:55432/rem_test uv run --project apps/api python -m pytest apps/api/tests/integration/api/test_video_projects.py -q
```

The executor now calls the real text route, the scene's TokenHub video route, Tencent Cloud MPS TTS when configured, and ffmpeg assembly. A green unit project test still does not prove a live provider call, PostgreSQL transaction, Celery dispatch or browser flow.

The S1-S6 project executor has a real Fast-mode smoke path:

```text
fast_draft      -> vod/gpt-5.5
seedance_clips  -> tokenhub/pixverse-video-c1 (3s / 360p / 9:16)
assemble_final  -> ffmpeg
audit           -> vod/gpt-5.5
```

The API/worker path requires PostgreSQL and Celery; the direct executor script is a provider-level smoke and does not prove the queue, project transaction or browser flow. Image steps run when a `tencent_vod_aigc` credential is present; the generated keyframe is passed to the video step as its first frame. TTS steps run only when a `tencent_mps` credential and a project `voice_id` are present; otherwise they fail closed with `TTS_PROVIDER_NOT_CONFIGURED` or `TTS_VOICE_REQUIRED` and must be skipped.

A full S1 API loop has been run against disposable PostgreSQL/Redis with the host API and Celery worker: 12 steps, 4 gates, `video_submit_attempted`/`video_submitted` events, and a final 720×1280 h264+aac artifact.

Docker full-stack acceptance has also passed. The API/worker image copies static ffmpeg 7.1 and ffprobe from `mwader/static-ffmpeg` (including libass) instead of installing Debian packages. The stack migrated to `0018_tencent_vod_aigc_provider`, ran the same S1 through API → Celery → PostgreSQL, returned a 720×1280, 4.467-second h264+aac artifact through the web container, and exposed four `provider_completed` receipts. Use `docker compose --env-file .env -f infra/docker-compose.yml up -d --build`; if host ports are occupied, add a temporary compose override rather than changing tracked defaults.

P1 duration-binding tests:

```bash
rtk uv run --project apps/api python -m pytest apps/api/tests/unit/video/test_video_project_executor.py -q
```

They cover the `scripts.voiceover` schema, `TTS_AUDIO_TOO_LONG` fail-closed behavior and `assemble_final.audio_truncated`. A real 4-second target produced a 2.856-second MPS voiceover and a final 4.466-second clip with `audio_truncated=false`.

Project video crash-safety tests:

```bash
rtk uv run --project apps/api python -m pytest apps/api/tests/unit/video/test_video_project_executor.py -q
```

They cover the append-only `video_submit_attempted` and `video_submitted` journal behavior: a retry resumes the stored task without resubmitting, and an attempt without a task id fails closed with `VIDEO_SUBMIT_UNRECONCILED`.

Provider receipt and idempotency gates:

```bash
rtk uv run --project apps/api python -m pytest apps/api/tests/unit/video/test_video_project_executor.py -q
rtk env TEST_DATABASE_URL=postgresql+asyncpg://reverse_engineer_mode:local-development-only@localhost:55432/rem_test uv run --project apps/api python -m pytest apps/api/tests/integration/api/test_video_projects.py apps/api/tests/integration/api/test_provider_settings.py -q
```

The unit tests cover image submit/resume and TTS receipt reuse/fail-closed paths. The PostgreSQL tests cover the append-only provider events, `GET /api/v1/video-projects/{id}/receipts`, and redaction of provider task ids. The integration gate needs migrations through `0019_video_project_assets`.

A real VOD image idempotency smoke executed the same image step twice: `submit_count=1`, `complete_count=2`, both using the same provider task id; the resumed receipt has `resumed=true` and empty image units.

The `scripts` schema now requires structured shots; a real `vod/gpt-5.5` smoke returned two 2-second shots and a concatenated voiceover. The TTS voice catalog is covered by the provider-settings integration test, and the frontend tests cover the verified-voice datalist plus the provider usage/receipts panel.

Sensitive product categories can set `brief.image_prompt` / `brief.video_prompt`; the S1 breast-pump run needed product-only, no-people prompts to pass VOD image safety. `DescribeTaskDetail` retries transient network errors up to three times, while the paid create remains fail closed. Audio mixing probes the concatenated video duration and passes `-t`, which prevents the static ffmpeg `apad + -shortest` hang.

Strict storyboard gates:

```bash
rtk uv run --project apps/api python -m pytest apps/api/tests/unit/video/test_video_project_executor.py -q
rtk npm --prefix apps/web test -- --run src/routes/__tests__/video-projects.test.tsx src/routes/__tests__/video-project.test.tsx
```

The `storyboards` step must return `{shots:[{index,duration_seconds,visual,voiceover,camera,on_screen_text}],notes}`; the prompt preserves the upstream shot count, indices and durations instead of regenerating them. Keyframe images prefer storyboard shot visuals and fall back to script shots when no storyboard is present. An explicit `brief.image_prompt` / `brief.video_prompt` still overrides generated visuals. A real strict-storyboard S1 run completed 12 steps and 4 gates with the storyboard carrying `camera` and `on_screen_text`; TTS produced 2.856 seconds, and the final 720×1280 artifact is 4.467 seconds with h264+aac and `audio_truncated=false`. All 12 receipts were returned without provider task ids or input digests.

Billing reconciliation gates:

```bash
rtk uv run --project apps/api python -m pytest apps/api/tests/unit/providers/test_tencent_billing.py -q
rtk env TEST_DATABASE_URL=postgresql+asyncpg://reverse_engineer_mode:local-development-only@localhost:55432/rem_test uv run --project apps/api python -m pytest apps/api/tests/integration/api/test_billing.py -q
rtk npm --prefix apps/web test -- --run src/routes/__tests__/billing.test.tsx
```

The adapter targets `billing.tencentcloudapi.com`, `DescribeBillSummaryByProduct`, version `2018-07-09`, with `PayType=consume`; it parses `SummaryOverview` into product totals and maps authorization failures to `BILLING_PERMISSION_REQUIRED`. The integration test proves the API returns product totals and does not leak the account UIN. The real call currently returns 403 because the `tencent_vod_aigc` key lacks `finance:DescribeBillSummaryByProduct` (`QcloudFinanceReadOnlyAccess`); this is an external permission gate, not a code failure. The web page at `/billing` shows monthly product totals and the required CAM permission. Billing totals are monthly product totals, not project-level attribution, and provider receipts remain usage-only with `estimated_cost=null` and `cost_basis="unpriced"`.

Scene input and controlled-asset gates:

```bash
rtk uv run --project apps/api python -m pytest apps/api/tests/unit/video/test_scenes.py apps/api/tests/unit/video/test_video_projects.py apps/api/tests/unit/video/test_video_project_executor.py -q
rtk env TEST_DATABASE_URL=postgresql+asyncpg://reverse_engineer_mode:local-development-only@localhost:55432/rem_test uv run --project apps/api python -m pytest apps/api/tests/integration/api/test_video_projects.py -q
rtk npm --prefix apps/web test -- --run src/routes/__tests__/video-projects.test.tsx src/routes/__tests__/video-project.test.tsx
```

`GET /api/v1/video-scenes` is the source of truth for scene inputs and steps. Project creation rejects missing non-asset inputs with `SCENE_INPUT_MISSING`; asset inputs are checked when the step runs with `SCENE_ASSET_REQUIRED`. `POST /api/v1/video-projects/{id}/assets` streams a video into the controlled output root, rejects non-video or empty files, probes with ffprobe, persists `video_project_assets`, and deduplicates the same project/kind/SHA-256. The integration test uses a mocked probe; it proves storage, persistence, project output, download and idempotency, not a real ffprobe run.

`video_analysis` extracts up to three keyframes with ffmpeg and sends them as OpenAI-compatible `image_url` content; the step output records `analysis_image_count`. S4 `assemble_final` uses the uploaded `live_footage` as its clip when no generated clips exist; S3 uses `source_video` only when motion control is deliberately skipped.

Real S2/S5/S3/S4 runs on the Docker full stack:

| Scene | Result |
| --- | --- |
| S2 | 10 steps / 4 gates, 4.033s 720×1280 h264+aac, `audio_truncated=false`, 1 subtitle cue, 3 provider completions |
| S5 | 10 steps / 4 gates, 4.033s 720×1280 h264+aac, `audio_truncated=false`, 6 product views, 3 subtitle cues, 3 provider completions |
| S3 | 9 steps / 3 gates, motion-control clip step skipped, 4.0s 720×1280 h264+aac, `audio_truncated=false`, CTA/URL once, 3 subtitle cues, 1 provider completion |
| S4 | 7 steps / 2 gates, 4.0s 720×1280 h264+aac, `audio_truncated=false`, brand+CTA, 2 subtitle cues, 1 provider completion |

S3/S4 sent two extracted keyframes to the text model. Every returned receipt omitted provider task ids and input digests. S3 is a source-video base remix, not a motion-transfer result; motion control still needs an authorized public reference video.

P1.6 subtitle, CTA, six-view and quality gates:

```bash
rtk uv run --project apps/api python -m pytest apps/api/tests/unit/video/test_video_project_executor.py -q
rtk uv run --project apps/api python -m pytest apps/api/tests/unit/media/test_ffmpeg_quality.py -q
rtk npm --prefix apps/web test -- --run src/routes/__tests__/video-projects.test.tsx src/routes/__tests__/video-project.test.tsx
```

`assemble_final` writes `subtitles/assemble_final.srt` from storyboard on-screen text or script voiceover, strips any model-written CTA/URL, and appends the server-owned brand/CTA line once. The SRT is passed to `FfmpegMediaAssembler` and burned with libass. The step output records `has_subtitles`, `subtitle_path`, `subtitle_cue_count`, and `quality` facts from `volumedetect`, `silencedetect` and `blackdetect`. `audit` uses the strict `{verdict, summary, findings, notes}` schema and is told to rely only on recorded facts.

S5 `vlog_strategy` requires exactly six `product_views`. S3 requires `product_url` and `cta_text`; S4 requires `brand_name` and accepts an optional `cta_text`. The real S3 run produced three distinct cues with the CTA and URL exactly once. The real S4 run produced a brand and CTA cue with no punctuation-only cue. A quality measurement failure records `quality.available=false`; it is not reported as a pass.

Quality review gate:

```bash
rtk uv run --project apps/api python -m pytest apps/api/tests/unit/video/test_review.py -q
rtk env TEST_DATABASE_URL=postgresql+asyncpg://reverse_engineer_mode:local-development-only@localhost:55432/rem_test uv run --project apps/api python -m pytest apps/api/tests/integration/api/test_video_project_reviews.py -q
rtk npm --prefix apps/web test -- --run src/routes/__tests__/video-project.test.tsx
```

`GET /api/v1/video-projects/{id}/review` evaluates 13 technical checks from recorded assembly facts, artifact hash, failed steps and receipts. `POST` records an append-only human decision; `pass` is rejected with `409 REVIEW_GATE_BLOCKED` when the technical verdict is `fail`. `GET .../review/bundle` returns a ZIP with the final MP4, SRT, contact sheet, review JSON, redacted receipts and project snapshot. Review receipts remove `task_id` and `input_digest`.

P1.7b ran S2/S5/S3/S4 twice each with local Private Gate assets. S2 used approved product reference images and both runs returned `pass`; S5 used an approved product reference image and both runs returned `warn` only on `silence_ratio`; S3 used an internal revision-needed source video and both runs returned `warn` only on `silence_ratio`; S4 used internal revision-needed live footage and both runs returned `warn` only on `silence_ratio`. No run failed. S3/S4 sent three keyframes to `video_analysis`, produced 10.033-second 720×1280 h264+aac artifacts with `audio_truncated=false`. The eight bundles are under ignored `outputs/p1.7b/reviews/` with an index at `outputs/p1.7b/review-index.md`; their receipts contain no provider task ids. operator recorded a human `pass` for all eight runs on 2026-11-08; the technical warnings remain in the review facts. Technical review and human pass are not publication, rights or commercial approval.

Paid-call guardrail gates:

```bash
rtk uv run --project apps/api python -m pytest apps/api/tests/unit/video/test_budget.py apps/api/tests/unit/video/test_video_project_executor.py -q
rtk env TEST_DATABASE_URL=postgresql+asyncpg://reverse_engineer_mode:local-development-only@localhost:55432/rem_test uv run --project apps/api python -m pytest apps/api/tests/integration/api/test_video_projects.py -q
rtk npm --prefix apps/web test -- --run src/routes/__tests__/video-project.test.tsx
```

`usage_from_events` sums `provider_completed` units and `*_submit_attempted` counts from PostgreSQL. Image, video and TTS steps call the budget guard after the unreconciled-attempt check and before recording a new paid submit. A cap hit raises `BUDGET_IMAGE_LIMIT`, `BUDGET_VIDEO_SECONDS_LIMIT`, `BUDGET_TTS_CHARACTERS_LIMIT` or `BUDGET_PAID_SUBMIT_LIMIT` without calling the provider. Resumed image/video tasks bypass the new-submit guard. `GET /api/v1/video-projects/{id}/budget` returns usage, limits, remaining and exhausted; the project page shows the four counters. Setting a limit to 0 forbids that category of paid call (rather than disabling the cap); unset or empty values fall back to the defaults. Costs remain unpriced; the guard limits usage units, not currency.

Production deployment gates:

```bash
rtk env REM_POSTGRES_PASSWORD=test-only REM_CREDENTIAL_ENCRYPTION_KEY=test-only \
  docker compose -p sv-agent-prod -f infra/docker-compose.prod.yml config
rtk uv run --project apps/api python -m pytest apps/api/tests/unit/tools/test_production_smoke.py -q
export REM_ACCESS_TOKEN=...
rtk uv run --project apps/api python tools/production_smoke.py \
  --base-url https://<PUBLIC_DOMAIN> --mode root
```

Pass the access token through `REM_ACCESS_TOKEN` (or specify another environment variable name with `--access-token-env <VAR>`) rather than as a raw CLI flag; `production_smoke.py` attaches `X-Access-Token` to every request and never prints the token plaintext. When no token is supplied and an endpoint returns `401`, it prints an actionable hint naming the expected environment variable.

Console base path gate:

```bash
rtk env VITE_BASE_PATH=/console/ VITE_API_BASE_URL=/console/api \
  npm --prefix apps/web run build
rtk grep -o '/console/assets/[^" ]*' apps/web/dist/index.html
rtk env REM_DATABASE_URL=postgresql+asyncpg://user:pass@host:5432/sv_agent \
  REM_CREDENTIAL_ENCRYPTION_KEY=test-only VITE_BASE_PATH=/console/ \
  VITE_API_BASE_URL=/console/api \
  docker compose -p sv-agent-prod -f infra/docker-compose.prod.yml \
  -f infra/docker-compose.prod.edge.yml config
```

The build must reference `/console/assets/`, and the compose config must attach web to `<EDGE_NETWORK>` via `infra/docker-compose.prod.edge.yml`. During the transition period the app is served at `https://<PUBLIC_DOMAIN>/console/` while the legacy Short Video Factory remains at `/`. After root cutover (`docs/operations/legacy-pink-console-retirement.md`), the root image serves `/` and `/console/*` redirects permanently.

Historical production acceptance on 2026-11-08: both `/` and `/console/` returned 200; the stack ran against managed `sv_agent` at migration `0019` (current head is `0032_data_align_mcp_idempotency`); the read-only smoke passed 5/5; one real S2 run produced a 6.033-second 720×1280 h264+aac artifact with 3 subtitle cues, `audio_truncated=false`, 9 redacted receipts and budget usage of 1 image, 6.04 video seconds, 65 TTS characters and 3 paid submits. Human review remains pending.

`docker-compose.prod.yml` keeps PostgreSQL, Redis and API off host ports and binds web only to `127.0.0.1:${REM_WEB_BIND_PORT:-8080}`. The local Postgres service is behind the `local-db` profile; production uses `REM_DATABASE_URL` for the managed `sv_agent` database. The host reverse proxy must terminate TLS and enforce the chosen access boundary; the current decision is public access with nginx rate limiting and `REM_SETTINGS_WRITE_TOKEN`. `production_smoke.py` is read-only and checks health, the six scenes, masked provider keys, the billing gate and project-list reads. With `--project-id`, it also checks budget, review and receipt redaction.

A local production-like stack was run under a separate Compose project and removed afterward. Six services were healthy, historical migrations reached `0019_video_project_assets` (current head `0032_data_align_mcp_idempotency`), web served the React shell on `127.0.0.1:8080`, API had no host port, the read-only smoke passed 5/5, and a file written to the outputs volume survived an API/worker restart. This proves the compose topology locally, not `<PUBLIC_DOMAIN>` deployment, DNS/TLS, the access boundary or a paid production run.

## Documentation consistency, repo slimming, and isolated clean-room tests (M3-7)

- **Doc consistency check**: `uv run --project apps/api python -m tools.ci.check_doc_consistency [--check-ua] [--strict-head]` scans living docs for sensitive ops metadata, validates local relative Markdown links, and optionally validates `.ua/` graph integrity and freshness.
- **Media archive slimming tools (synthetic tests only)**: `uv run --project apps/api python -m unittest discover -s tools/repo_slimming/tests -v`.
- **Root-cutover smoke mode**: `tools/production_smoke.py --mode root` verifies root SPA serving, `/console/*` `301`, `/console/health/ready` compat, explicit `301`/`410` legacy routes (zero silent `404`), and `/metrics` returning `404`.
- **Oumomo clean-room experiment tests (`SUP-012`)**: public tests run via `uv run --project apps/api python -m unittest discover -s tools/oumomo_experiments/tests -v`; private validator tests referencing `outputs/.../validate_evidence.py` are isolated under `tools/oumomo_experiments/private_tests/` (see `tools/oumomo_experiments/README.md`).

## CI zero-skip and configuration parity gates

GitHub Actions (`.github/workflows/ci.yml`) generates an ephemeral, log-masked `REM_CREDENTIAL_ENCRYPTION_KEY` at job runtime instead of committing a literal test key, installs `ffmpeg` with `libass` (`subtitles` filter), provisions a dedicated concurrency database via `tools/ci/prepare_concurrency_db.py`, and enforces:

- **Zero unexpected skips** (`tools/ci/check_zero_skips.py`): parses pytest JUnit XML, Vitest JSON (`--no-allowOnly --reporter=json --outputFile.json=test-results/frontend-report.json`), and Playwright JSON (`forbidOnly: true`, `test-results/e2e-report.json`). Any skipped test (`skip`, `skipif`, `xfail`, `pending`, `todo`) not explicitly listed with a non-empty `reason` in `tools/ci/allowed_skips.json` fails CI. Required concurrency, FFmpeg/libass, and config-parity tests must appear as executed and passed.
- **Configuration key parity** (`tools/ci/check_config_parity.py`): verifies `.env.example` has zero duplicate keys, all six required tuning variables are forwarded in `infra/docker-compose.prod.yml` `x-api-environment`, every key/interpolation referenced by `infra/docker-compose.prod.yml` is documented in `.env.example`, and every non-exempted key in `.env.example` is forwarded in `x-api-environment` (exemptions live in `PROD_API_ENV_EXEMPTIONS` with explicit reasons and must not be forwarded).

```bash
rtk uv run --project apps/api python -m unittest discover -s tools/ci/tests -v
rtk uv run --project apps/api python -m tools.ci.check_config_parity
```

## Sage Epoch 1.4 contract pin and zero-skip gates

Repository-root `contracts-pin.json` pins `Sage-Native-soul` Contract Epoch `1.4` (44 locked files, `pin_state: "pinned"`). It is generated and verified strictly by `tools/ci/generate_contracts_pin.py` and Soul's `scripts/dev/verify-pin.mjs` (CI never uses `--worktree`).

`SOUL_CONTRACTS_ROOT` must point to the **`Sage-Native-soul` repository root** (the directory that directly contains `docs/contracts/contracts-pin.json` and `scripts/dev/verify-pin.mjs`), **not** the `docs/contracts/` subdirectory:

```bash
export SOUL_CONTRACTS_ROOT="/path/to/Sage-Native-soul"
export SAGE_REQUIRE_CONTRACTS=1
```

Contract tests always fail closed (zero skips) when `SOUL_CONTRACTS_ROOT` is unset, missing a pinned file, or has a SHA-256 mismatch.

```bash
# Verify contracts-pin.json matches the pinned commit (no --worktree)
rtk uv run --project apps/api python -m tools.ci.generate_contracts_pin --soul-root "$SOUL_CONTRACTS_ROOT" --check
rtk node "$SOUL_CONTRACTS_ROOT/scripts/dev/verify-pin.mjs" contracts-pin.json "$SOUL_CONTRACTS_ROOT"

# Run backend, frontend, and gateway contract suites
rtk env SOUL_CONTRACTS_ROOT="$SOUL_CONTRACTS_ROOT" SAGE_REQUIRE_CONTRACTS=1 \
  uv run --project apps/api python -m pytest apps/api/tests/contracts infra/tests -q -rs
rtk env SOUL_CONTRACTS_ROOT="$SOUL_CONTRACTS_ROOT" SAGE_REQUIRE_CONTRACTS=1 \
  npm --prefix apps/web test -- --run src/contracts
```

When running the frontend suite inside `node:22.22-alpine`, mount the Soul checkout read-only and pass both env vars:

```bash
rtk docker run --rm -v "$PWD:/repo" -v "$SOUL_CONTRACTS_ROOT:/soul:ro" -w /repo/apps/web \
  -e SOUL_CONTRACTS_ROOT=/soul -e SAGE_REQUIRE_CONTRACTS=1 \
  node:22.22-alpine npm test -- --run src/contracts
```

To emit and check `test-results/gate-result.json` (`sv-agent-gate-result-v1`, see `apps/api/tests/contracts/README.md` for field definitions and ownership rules):

```bash
rtk uv run --project apps/api python -m tools.ci.emit_gate_result \
  --pin contracts-pin.json --pin-ok \
  --backend-junit test-results/contracts-backend-junit.xml \
  --frontend-json apps/web/test-results/contracts-frontend-report.json \
  --infra-junit test-results/contracts-infra-junit.xml \
  --mode local --out test-results/gate-result.json
rtk node "$SOUL_CONTRACTS_ROOT/scripts/generate-evidence-bundle.mjs" \
  --repo SV-Agent --wave R-Wave-1 --repo-dir . \
  --gate-report test-results/gate-result.json --skipped-contracts 0 \
  --out test-results/evidence-bundle.json
```

## Split CI gates (`pr-quick` / `main-full`), acceptance ledger, and frontend checks (M3-6)

- **`pr-quick`** (every `pull_request`): runs pinned Soul contract verification, config parity, FFmpeg manifest check, acceptance ledger template check, `infra/docker-compose.prod.yml config -q`, `viral_replication` & `oracle`, `momcozy_assets` Layers 1–2, `alembic upgrade head` + `alembic check` (zero drift), `ruff`/`mypy`, non-FFmpeg backend unit/contract/API tests (explicitly `--ignore`d via `tools.ci.ffmpeg_media_manifest --pytest-ignore-args`, zero skips), `infra/tests` (including `test_e2e_overlay_security.py`), OpenAPI TS drift check, `npm run lint`, split `typecheck:app` / `typecheck:test`, Vitest zero-skip gate, `npm run build`, `npm run check:bundle`, `scan_seller_sanitization`, and emits `gate-result-pr-quick.json` (`sv-agent-gate-result-v1`).
- **`main-full`** (`push` to `main` / `sv/M3-integration`, `workflow_dispatch`, or PR label `run-full-gate`): adds `momcozy_assets` Layer 3, full backend suite with PostgreSQL concurrency DB, real `ffmpeg`/`libass` media tests (`tools.ci.ffmpeg_media_manifest --require-executed-args`), migration reversibility (`test_single_head_reversibility_compose_path_and_zero_drift`), blocking `npm audit --audit-level=high`, blocking `pip-audit` (exemptions only via `tools/ci/pip_audit_ignores.json` with reason, reachability analysis, and expiry date), and **3 consecutive Playwright E2E runs** against the hardened production compose overlay (`infra/docker-compose.prod.yml` + `docker-compose.prod.build.yml` + `docker-compose.e2e-overlay.yml`), emitting `gate-result-main-full.json`.
- **Frontend TypeScript split & bundle budget**:
  - `npm --prefix apps/web run typecheck:app` checks production `src/` without test globals (`tsconfig.app.json`).
  - `npm --prefix apps/web run typecheck:test` checks tests and configs (`tsconfig.test.json`).
  - `npm --prefix apps/web run check:bundle` enforces entry JS/CSS raw and gzip budgets against `apps/web/dist/index.html`.
- **D-77 acceptance ledger**: templates and runbooks live under `docs/governance/acceptance/`. Validate templates with `uv run --project apps/api python -m tools.ci.check_acceptance_ledger --check-template` and signed releases with `--strict --expected-sha256 <sha>`.

## Studio frontend gates

The new seller-facing web app `apps/studio` (`ADR 0025` / `AD-8`) uses Node `22.12–22.x`, React 19, Vite, TypeScript strict mode, Tailwind CSS v4, shadcn/ui engineering wiring, TanStack Query, and react-router, communicating strictly with same-origin `/api/v1` via `HttpOnly` session cookies and CSRF tokens (zero `Authorization` headers, zero `/api/desktop/v1` or `/mcp/v1` calls, zero tokens in browser storage).

```bash
rtk uv run --project apps/api python -m tools.ci.generate_openapi_types --check
rtk npm --prefix apps/studio ci
rtk npm --prefix apps/studio run lint
rtk npm --prefix apps/studio run typecheck
rtk npm --prefix apps/studio test -- --run
rtk npm --prefix apps/studio run build
rtk npm --prefix apps/studio run check:bundle
rtk npm --prefix apps/studio run e2e
```

- **Dual-target OpenAPI types**: `tools.ci.generate_openapi_types` generates and drift-checks both `apps/web/src/api/generated/openapi.ts` and `apps/studio/src/api/generated/openapi.ts` offline from the FastAPI schema.
- **Guards in `lint`**: `studio-i18n/no-literal-jsx-text` rejects hardcoded visible JSX text and user-facing attributes (`aria-label`, `placeholder`, `title`, `alt`); restricted-global/property/syntax rules block direct browser storage access, `fetch` outside `src/api/` (and SSE hook), and `/api/desktop/v1` or `/mcp/v1` literals.
- **Mocks**: dev and tests load W0-2/B7/B8 synthetic fixtures directly from `docs/product/studio/mocks/` without duplication; toggle to a real backend with `VITE_USE_MOCKS=false`.
- **Bundle budget & zero-`.map` guard**: `apps/studio/scripts/check-bundle-budget.mjs` enforces tightened entry JS/CSS raw and gzip budgets (`320 kB` raw / `100 kB` gzip entry JS; `75 kB` raw / `14 kB` gzip entry CSS), plus four guards: (1) zero `.map` files anywhere inside deployable `dist/` (`build.sourcemap` defaults to `false` and `serve-dist.mjs` returns `404` for `.map`), (2) every lazy JS chunk must stay `<= 40 kB gzip` (printing filename and size on failure), (3) entry JS sourcemap (generated into a disposable temp directory via `STUDIO_BUILD_SOURCEMAP=hidden` during `check:bundle` and removed immediately) must contain zero `src/features/**/messages*.ts` files, and (4) entry JS must contain zero `src/i18n/locales/en-US/*` files (the English locale pack loads on demand in `I18nContext.tsx` with skeleton wait on initial `en-US` render, previous-language retention during switches, and visible alert fallback on load error). Routing uses declarative `BrowserRouter` + `Routes` + `React.lazy` + `Suspense` wrapped in chunk-aware `ErrorBoundary` (ESLint `no-restricted-imports` forbids Data Router APIs such as `createBrowserRouter`, `RouterProvider`, `useBlocker`, and `useLoaderData`; see `handoffs/F1-BUNDLE.md` for alternatives). Vite's default `modulePreload` stays enabled so lazy routes avoid multi-hop serial dependency waterfalls. To keep entry JS compact, `src/features/operationRecovery.ts` imports error helpers directly from `src/api/http.ts` rather than the full `src/api/client.ts` barrel.
- **E2E isolation**: `npm --prefix apps/studio run e2e` serves `apps/studio/dist` with the W0-2 mock API middleware on `127.0.0.1:15175` (override via `STUDIO_E2E_PORT` or `STUDIO_E2E_BASE_URL`) and the dev-only showcase server on `127.0.0.1:15176` (`STUDIO_DEV_E2E_PORT`), asserts zero forbidden requests or `Authorization` headers, scans `localStorage`/`sessionStorage`/`IndexedDB`/`document.cookie` for tokens, verifies dual-viewport redlines (`1440×900`, `1024×768`), tests keyboard interaction across components, and runs `axe-core` accessibility checks.
- **Design tokens & guards**: `npm --prefix apps/studio run tokens:check` verifies `src/styles/tokens.css` is strictly generated from `docs/product/studio/design/tokens.json` (plus approved F0 G-16 `z-index`, durations, and backdrop opacity). In Tailwind v4, defining `--spacing-{xs,sm,md,lg,xl,2xl}` inside `@theme` shadows `--container-*` widths (causing `.max-w-md` to compile to `14px` instead of `28rem`). `scripts/generate-tokens.mjs` therefore scopes named spacing and component/layout dimension tokens to Tailwind v4 semantic namespaces (`--width-*`, `--height-*`, `--size-*`, `--padding-*`, `--margin-*`, `--gap-*`, `--space-*`, `--inset-*`) inside `@theme` while keeping `--spacing-{xs..2xl}` and `--spacing-select-max-h` in `:root` for direct CSS `var(--spacing-*)` lookups; icon/skeleton utilities use numeric `--spacing` multipliers (`h-4 w-4`, `h-5`, `h-6`). Both `check-design-tokens.mjs` (when `dist/assets/` exists) and `check-bundle-budget.mjs` run `scanDistCssForSpacingShadowing` to fail closed if any built `max-w-*`, `min-w-*`, `w-*`, `h-*`, or `size-*` rule references `var(--spacing-*)`. `npm --prefix apps/studio run lint` runs ESLint design guards blocking color literals, Tailwind default palettes, arbitrary value classes, inline visual styles, native `<select>` / `<input type="checkbox">` / `<input type="radio">`, ambiguous `xs..7xl` size scales on `w-/h-/size-/min-h-/max-h-` (`studio-design/no-ambiguous-size-scale`), and G-15 contrast violations.
- **Session-scoped operation recovery**: `src/features/operationRecovery.ts` binds every recovery record to `{ tenant_id, user_id }`, discards mismatched records on read (fail-closed when unauthenticated), exposes shared helpers (`matchesRecoveryScope`, `writeScopedRecoveryRecord`, `readScopedRecoveryRecord`, `clearStudioRecoveryStorage`) for feature recovery modules (such as F2a `intentRecovery`), and clears all `sv-studio.*` keys on `logout()`.
- **Visual regression**: baselines for the authenticated shell and dev-only component showcase (`1440×900` and `1024×768`) are generated and verified inside the pinned `mcr.microsoft.com/playwright:v1.62.1-noble` container using `npx playwright test -c playwright.visual.config.ts` (CI `main-full` runs the exact same container step). To regenerate baselines after approved design changes, pass `--update-snapshots` inside that same container image.
