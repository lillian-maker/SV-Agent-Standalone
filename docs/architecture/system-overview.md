# System Architecture

## Purpose

FactFrame turns bounded product sources into evidence-bearing facts, then into typed, validated and versioned short-form commerce scripts and Storyboards. Its core value is the evidence chain, not generic text or media generation. Momcozy is the primary Brand Workspace; it does not replace the platform identity or the PostgreSQL fact model.

```text
manual form / public Schema.org Product
                 │
                 ▼
ProductSource → immutable ProductSnapshot → ProductFact ledger
                                                │ confirmed / locked only
                                                ▼
                                      ScriptGeneration + Job
                                                │ Celery/provider
                                                ▼
                              append-only ScriptVersion + ValidationReport
```

## Runtime components

- `apps/web`: React/Vite client. It renders database-backed resource state, never model reasoning.
- `apps/api`: FastAPI HTTP contract, application use cases, pure domain rules and infrastructure adapters.
- PostgreSQL: authoritative sources, snapshots, facts, jobs, execution ledgers,
  outbox events, generations and versions. The additive SV-Agent namespace holds
  Task/Run current heads, immutable revisions/envelopes and one factual event timeline.
- Redis: Celery broker/result transport only. Deleting a Celery result cannot change a terminal Job.
- Celery worker: receives only a Job UUID, reloads all inputs from PostgreSQL and uses row locks for terminal replay.
- Outbox reconciler: a separate database-backed process that retries pending
  delivery intent; it does not depend on Celery Beat and never takes over a
  running Worker execution.

The deployment is a modular monolith. Domain models do not depend on FastAPI or SQLAlchemy. API routes convert typed HTTP schemas to application commands. Repositories flush but do not implicitly commit; transaction boundaries live in use cases/routes/workers.

SV-Agent application use cases are localized under `apps/api/app/application/sv_agent/`.
Orchestration and the four read-only projections are explicit submodules; closed read-tool contracts,
execution and registry support live under `sv_agent/read_tools/`. Both package initializers remain
side-effect free, so callers import the named submodule Interface instead of depending on an umbrella
façade. Domain, ports, PostgreSQL adapters and HTTP modules remain separate seams.

The fourth projection, Approval and Replay, reads version-bound ApprovalRequests, exact matching
DecisionEvents and the shared Task/ToolRun/Decision sequence through
`GET /api/v1/sv-agent/tasks/{task_id}/replay`. It keeps decision state separate from stale scope,
anchors all visible records to one per-Task replay snapshot fingerprint (maximum visible sequence
plus visible event count), rechecks that fingerprint and the
current Task/Run heads after projection, and exposes only bounded public statements plus safe
sequence/revision metadata beyond the existing route-bound Task/Run identity. Approval target
currentness is closed to canonical `SvArtifactRecord` types with an exact identity/version/digest
and scope binding; an external Script/Storyboard approval target fails closed until it has an
authoritative resolver. It cannot decide an approval, write business state, dispatch a Tool,
call a provider, render or publish.

## Capability planes

The repository contains two local evidence planes and one bounded external signal source that are deliberately outside the application runtime:

- `tools/oumomo_experiments` and `outputs/oumomo-reverse-engineering` form a clean-room Experiment Evidence context with append-only file ledgers, hashes and findings.
- `tools/momcozy_assets` and the `outputs/momcozy-content-assets` asset root (tracked in this private repository since 2026-12-05) form a local Momcozy Asset Intelligence context with Asset Bundles, provenance and QA.
- `docs/research/leap/public-report-evidence.md` records a dated public LeapAI cross-platform report as Content Performance Intelligence. It preserves the displayed window, aggregates, rankings and method gaps without importing report output into PostgreSQL.

These planes can support capability findings, creative hypotheses and roadmap decisions, but they do not write Product Facts or application state. Reported selling points must pass the same confirmed/locked fact gate as every other claim. Their relationship is documented in [`CONTEXT-MAP.md`](../../CONTEXT-MAP.md) and [`docs/product/capability-model.md`](../product/capability-model.md).

`tools.momcozy_assets.aggregate_index` is a local deep Module over an explicitly marker-approved Momcozy Brand Workspace root. Its read-only compile Interface hides recursive source discovery, closed source schemas, Bundle contract validation, C/D/E ledger and Batch F plan reconciliation, scoped channel metadata, disposition normalization, duplicate/conflict checks, closed-value privacy projection, pre/post content-digest drift detection, stable sorting and JSON/Markdown rendering. The separate CLI publishing path creates an immutable digest release and atomically switches one current manifest only after both projections are complete and atomically installed; a blocked or failed build cannot replace the current release. The current local result covers all 244 Bundle records but remains `partial`: Batch metadata covers 235, Channel 12 and Concept Group 198; no separate Commercial Approval record is present. The generated files stay inside the ignored private asset root and are not a PostgreSQL fact source or runtime connector.

`tools.momcozy_assets.private_gate` is the read-only local acceptance Interface over that Module. It compiles the approved root twice, binds a tracked non-sensitive baseline to the complete projection digest, and uses owned non-writable directory descriptors to validate and reread the canonical current manifest plus immutable release schema, internal digest and rendered bytes. It emits only a bounded Gate Receipt and does not publish, repair, access network/database/Redis/Celery or create Product Facts. Public GitHub-hosted CI executes only committed synthetic fixtures; a local scheduler may invoke the same private gate against the ignored library. These paths are physically separated, and neither public CI nor scheduling upgrades technical validation into Commercial Approval, deployment or production acceptance.

`ProductConnector` owns the `ParsedProduct` ingress DTO returned by connector implementations. `SchemaOrgProductConnector` imports and produces that port type; the port layer has no adapter dependency. The DTO retains bounded parser output and resolution evidence at the connector Interface without turning either into a Product domain entity. A unit-level architecture check rejects future `app.ports → app.adapters` imports. This ownership change does not alter HTTP, parsing, persistence or Worker behavior.

The Phase 1 `CreativeComparisonLab` is a read-only application Module behind `GET /api/v1/scripts/{script_id}/creative-comparison`. It reads two append-only Script Versions, obtains the current Product Facts and `statement_timestamp()` in one Fact query, and evaluates both candidates against that shared observation. Product Truth eligibility, stored validation, live validation and comparability findings remain distinct; external Performance, Experiment and Asset evidence stays explicitly `unavailable`. The Web compare page consumes one Projection and switches Script/Storyboard/Asset lenses locally. `VITE_CREATIVE_COMPARISON_LAB=false` restores the legacy field-diff view. This capability creates no comparison identity, decision, render or publication state.

The selected Insight/Performance design deepens that same Module rather than introducing a standalone Insight Hub. D1 supplies typed public reviewed-package contracts, closed missing-value semantics, one committed Synthetic Fixture, and implementation-private `UnavailableComparisonEvidenceReader` / `InMemoryComparisonEvidenceReader` seams. They are deliberately not wired into a route, `CreativeComparisonLab`, PostgreSQL, filesystem or private evidence. A later `creative-comparison-view-v2` may compile a deterministic Decision Brief through this seam; the caller still supplies only the existing Script and Control/Variant identities. The first eligible source would be a public, reviewed, digest-bound offline Performance package selected by a separate deployment-local binding registry using one frozen Product Snapshot's database id, recomputed canonical digest and closed evidence context. The portable package does not contain FactFrame runtime identity, and this manual selection alone does not prove Market/Model/Variant equivalence. Brand/title/category similarity is never a binding. The audited Leap bottle-washer/warmer subject and the M5 private asset baseline therefore remain unjoined. D2 remains separately approved work; the current Module still performs no package/filesystem/network I/O.

## Evidence and immutability

`ProductSource` stores only necessary bounded fields. A re-parse creates a new `ProductSnapshot`; existing snapshots are never updated. Concurrent imports of the same normalized public URL converge on one source through a partial unique index and upsert. `ProductFact` includes claim, typed value, evidence kind, locator, bounded excerpt, confidence and state. Manual APIs always stamp `user_assertion/manual-form`; only trusted connectors can create `source_field` evidence.

Every `ScriptGeneration` binds a snapshot digest, an ordered `selected_fact_ids` list, an explicit `excluded_fact_ids` deny-set, configuration, the complete versioned CreativePattern definition, provider/model and prompt contract version. The selected list is non-empty, unique, limited to confirmed/locked facts from the latest snapshot, and its order is provider priority; excluded IDs are unique, disjoint, and must belong to that snapshot. Both lists enter the input digest, read API and export. Each `ScriptVersion` binds that generation and retains its complete validation report. Derived versions use `parent_version_id` and append a new record. PostgreSQL triggers reject updates/deletes to snapshots, generations and versions, reject deletion or evidence mutation of facts, and reject any mutation after a fact is locked. `JobEvent` and `ImportAttempt` are also append-only; their database sequence is the only timeline ordering source.

The implemented P1.2a revision path is deliberately narrower than a free-form editor: a request supplies one selected frozen Fact ID for every existing shot and an idempotency key. The server rejects blocked parents, stale facts, incomplete/repeated indices and excluded or out-of-contract facts; it preserves phase/timing and all server-owned creative fields, then rebuilds only voiceover, caption, product claims and supported Fact IDs from the chosen fact's stored claim. The child is saved only after the frozen contract validates, with fixed `fact_rebind/local_operator/fact_rebind` provenance and a request digest. PostgreSQL permits either legacy null provenance or that exact complete provenance tuple, and makes `(parent_version_id, operation_key)` unique. No client-supplied title, copy, timing, author or free-text reason is accepted before the separately approved tenant/approval design.

P1.3a compiled the original frozen contract; P1.3b compiled duration-sensitive `p1.3b`/`1.2` definitions. P1.3c now compiles new patterns into `p1.3c`/`1.3`: 15/30/45-second defaults use 3/4, 4/6 and 5/8 phase/shot topology, while a closed audience profile only changes frozen server-owned scene/prop copy. An optional Promotion Fact is a separate immutable, time-bounded contract, never a selected product claim; it may render only in the final CTA slot and is rechecked at queue, provider execution, version save, preflight and approval. Provider, renderer, validator, storyboard and revision paths reload the frozen object rather than the live registry. Old `1.0`, `p1.3a` and `p1.3b` generations use only their stored plans and are never reinterpreted. The read-only pattern catalog gives the Web a duration/language-specific preview that renders every shot; provider payload excludes audience profile, resolved copy and promotion.

## Job semantics

Product import:

```text
queued → fetching → parsing → succeeded
                      └──────→ failed
```

Script generation:

```text
queued → generating → validating → succeeded
                              └──→ validation_failed
```

`(job_type, idempotency_key)` is unique. Reusing the key with the same input digest returns the original Job; a different digest returns `IDEMPOTENCY_CONFLICT`. A queue transaction creates the Job, its initial `JobEvent`, and one immutable-intent `OutboxEvent` together. The API may nudge that exact outbox event for low latency; the reconciler independently leases and publishes pending or expired events. Broker publication failure releases the lease to `pending` with bounded exponential backoff and writes a delivery event, while the Job remains `queued`; it is not a business `FAILED` result. A delivery cycle that reaches its configured attempt or age limit becomes `OutboxEvent.dead`, writes `dispatch_dead_lettered`, and no longer consumes reconciler work. Only a deployment-channel operator command can create the next `pending` delivery cycle; no anonymous HTTP retry endpoint exists before P1.5.3 tenant/auth. The delivery lease is fenced by a random token, so an old publisher cannot acknowledge a newer claim. A crash after send but before the published acknowledgement can produce a duplicate message, and the Job Worker remains responsible for suppressing duplicate business execution.

Celery uses late acknowledgement, disables failure ACK and enables worker-lost rejection. SQLAlchemy/OS infrastructure failures are not converted into business failure states: both tasks automatically retry them with capped exponential backoff, and Celery retry messages enter the same fenced redelivery path. Workers lock the Job before state changes, ignore ordinary duplicate deliveries while it is running, and only resume a running Job for broker redelivery or an explicit Celery retry. `attempt_count` is also the execution fencing token: every transition, failure and result write must match the token acquired at start, so a stale Worker cannot overwrite a newer delivery. Every Job state or attempt change appends a `JobEvent`. Each product-fetch execution appends bounded `ImportAttempt` observations (`started`, `parsed`, terminal) with URL/DNS/response digests and an optional Snapshot ID, never raw pages or credentials. The reconciler only publishes `queued` Jobs; it never auto-reclaims `fetching`, `parsing`, `generating`, or `validating` without a separately approved execution-lease and provider-idempotency design. A terminal Job—including `FAILED` without a script version—is replayed without invoking the provider or appending another version.

The Web client retains a bounded versioned `sessionStorage` operation record only for URL imports and script generation. It freezes the route, JSON payload and idempotency key before POST. A transport failure or a 2xx response that is not JSON becomes an `unknown` operation rather than a new submission; if a same-origin, query-free `Location: /api/v1/jobs/{id}` is present, the client opens that existing Job directly. The only recovery action replays the exact stored body and key, relying on the server idempotency contract to converge on one Job. No response body is stored or shown. Job polling pauses while hidden, backs off read failures, stops at terminal/dead-letter state and offers a GET-only reconnect control.

## Validation pipeline

The fixed order is structure, timeline, factuality, excluded-fact deny-set, server-owned creative contract and prohibited claims. Findings are sorted by `(path, rule_id)` for deterministic output. A script is acceptable only when there are no blocking findings. Every shot must declare a product claim, the rendered voiceover/caption must exactly match that declaration, and the declaration must exactly match one referenced fact from the same snapshot in `confirmed` or `locked` state. An excluded fact's normalized claim cannot appear in any visible field: phase purpose, voiceover, caption, visual/action/acceptance directions, declared product claim, title, tag or shooting list; it produces `FACT_EXCLUDED`. All other visible copy is replaced with a small server-owned template vocabulary and independently validated. The Worker rechecks selected fact readiness and excluded-fact snapshot ownership before calling a provider, then locks and reloads both sets in the same transaction that validates and saves the version. Prohibited-claim rules still scan every visible script field. Timeline checks include zero start, no overlap, at most 0.1-second gaps, target-end tolerance and conservative English/Chinese speaking rates.

## URL safety

The URL connector accepts only query-free, fragment-free HTTP/HTTPS URLs on their scheme's standard port and rejects credentials. The API resolves every A/AAAA address before persistence and requires public IPs; the Worker repeats validation, tries every address from that validated DNS snapshot while preserving the original Host/TLS SNI, disables environment proxies and redirects, and applies DNS, phase and total deadlines plus a 1 MiB body limit. MIME types are matched exactly. Connector-extracted and manually entered images are capped and each independently passes the same public URL/DNS policy before persistence. It accepts HTML or direct JSON Schema.org Product data, persists only bounded extracted fields, and maps network failures to URL-free stable errors. Re-importing the same safe URL reuses the source and appends a snapshot. It never runs page JavaScript or asks an LLM to invent missing data.

## Provider boundary

`ScriptProvider` receives a typed request containing the snapshot identity, ordered confirmed/locked selected facts, the explicit excluded-fact deny-set, and the exact persisted `PatternDefinition`. The service overwrites provider-supplied duration, language, audience, snapshot identity and non-claim visible copy with the persisted/server-owned contract before validation; the audience is omitted from the OpenAI-compatible Provider payload. Validation enforces the compiled phase order, phase-to-shot role plan, weighted timeline budget, versioned speaking rate, fact binding and server-owned copy. `DeterministicScriptProvider` powers local/E2E execution. `OpenAICompatibleScriptProvider` requests a strict schema in which every object rejects extra properties and every field is required, permits one format-repair attempt, records that attempt on the Job, and maps rate limit, availability and invalid output to stable domain errors. Missing, empty or whitespace-only provider credentials fail readiness and task creation rather than leaving a queued Job. A provider credential now resolves from an enabled `provider_credentials` row first, then from an environment fallback.

## Provider credentials and open access

`provider_credentials` stores one encrypted key per provider in the shared matrix: Tencent TokenHub, Tencent VOD relay, DeepSeek, OpenAI, Anthropic, poyo.ai, Seedance, SiliconFlow, Tencent Cloud MPS, Tencent Cloud VOD AIGC and ElevenLabs. Tencent Cloud MPS stores its `SecretId` and `SecretKey` together as one encrypted `SecretId:SecretKey` value; VOD AIGC stores `SubAppId:SecretId:SecretKey`. `GET /api/v1/settings/providers` returns the catalog plus `configured`, `masked_key` (last four characters), `source` (`database` or `environment`), revision and timestamps. It never returns plaintext. `PUT` and `DELETE` write through one application service; the API and Worker both resolve through the same service, so a UI key takes effect without a restart. Encryption uses Fernet with `REM_CREDENTIAL_ENCRYPTION_KEY`. When that key is absent, writes fail closed with `CREDENTIAL_ENCRYPTION_UNAVAILABLE`; reads still work for environment fallbacks.

The application has no login, session, account, tenant or RBAC layer. Every route is reachable without a credential. `REM_SETTINGS_WRITE_TOKEN` is optional: when set, provider mutations require `X-Settings-Token`, while all reads stay open. The default is open. This posture is a local or network-boundary deployment decision, not an authorization model, and it does not make writes safe on the public internet by itself.

## Video generation runtime

ADR 0008 implements an asynchronous TokenHub text-to-video path. `video_generations` stores the mutable head; `video_generation_events` is append-only. The API queues a generation with an `Idempotency-Key`, dispatches a Celery task, and exposes the current head plus a controlled artifact download. The worker resolves the `tokenhub` credential, submits to the provider family endpoint, persists the private provider task id, polls, downloads the temporary output immediately, computes SHA-256 and probes it with ffprobe. The provider task id is not returned by the API. A `submit_attempted` event is committed before the paid call; a retry that sees it without a task id fails closed with `VIDEO_SUBMIT_UNRECONCILED` instead of risking a second charge.

Five video models are routed across six scenes. S1 uses MiniMax H3, S2/S5 use Kling V3, S3 uses Kling Motion Control V3, S4 uses Kling V4 and Fast uses PixVerse C1. Real smoke tests succeeded for text-to-video on PixVerse C1, Kling V3, Kling V4 and MiniMax H3, and for first-frame generation on all four; Kling V4 Omni reference-image generation also succeeded. Kling motion-control request mapping and the S3 `motion_video_url` path are implemented; a production S3 run passed the technical gate on 2026-11-09 using official Momcozy source and motion references, with human review pass.

`FfmpegMediaAssembler` normalizes clips to one resolution and frame rate, concatenates them, mixes voiceover and music, optionally burns an SRT when the ffmpeg build includes libass, and probes the final MP4. When audio is present it probes the concatenated video duration and uses `-t` to bound the output, avoiding the `apad + -shortest` hang seen with static ffmpeg. It is covered by real ffmpeg tests; the subtitle test skips on builds without libass, while the API image copies static ffmpeg 7.1 and ffprobe from `mwader/static-ffmpeg` with libass instead of installing Debian packages.

`TencentVodAigcImageProvider` implements Tencent Cloud VOD `CreateAigcImageTask` and `DescribeTaskDetail` with TC3-HMAC-SHA256, `SubAppId:SecretId:SecretKey`, `ModelName:ModelVersion`, reference images, task polling and stable image error codes. `DescribeTaskDetail` retries transient network errors up to three times; the paid create remains fail closed. `OG:image2_high` has passed real 1024×1024 and 1440×2560 smoke, and a real `keyframe_images → seedance_clips` run used the generated image as the PixVerse first frame. `TokenHubImageProvider` remains behind the same port for the OpenAI-compatible path; its selected TokenHub service IDs are still unavailable (`400`) and `vidu-image-q2` still returns `402` until postpaid billing is enabled. `TencentMpsTtsProvider` implements Tencent Cloud MPS `TextToSpeech` with TC3-HMAC-SHA256, TTS-L1 `ExtParam`, `AudioData`/`AudioUrl` handling and stable TTS error codes. The real smoke passed with `tts-l1-v3` and `5mZxJZhSmJTjL7GoYfYI`, producing a 2.688-second MP3; the executor `tts_audio` step produced 3.168 seconds, and ffmpeg mixed it with a real PixVerse clip into a 360×640, 1.03-second MP4 with audio. `tts-l1-multilingual_v2` is rejected by the underlying `t2a-v2`, and `DescribeVoices` `s1_` voices may not be compatible with TTS-L1 models. Music, video editing and publishing remain future work.

## S1-S6 project orchestration

`video_projects` stores one project head with a JSONB step list; `video_project_events` is append-only. The API creates a project from `SCENE_CATALOG`, starts one step, dispatches a Celery task, and the worker executes it with `VideoProjectStepExecutor`. Text steps use `vod/gpt-5.5` with `tokenhub/deepseek-v4-flash` fallback; image steps use `TencentVodAigcImageProvider` when a `tencent_vod_aigc` credential is configured, and the first generated keyframe becomes the downstream video's first frame; the clip step uses the scene's TokenHub video route; the TTS step uses `TencentMpsTtsProvider` when a `tencent_mps` credential is configured and requires `brief.voice_id`; `assemble_final` mixes the TTS audio with `FfmpegMediaAssembler`. The `scripts` schema now carries a duration-bound `voiceover` and structured shots; the `storyboards` schema requires shot index, duration, visual, voiceover, camera and on-screen text while preserving the upstream shot count and indices. Keyframe images prefer storyboard visuals and fall back to script shots. TTS rejects audio longer than the target video plus one second with `TTS_AUDIO_TOO_LONG`, and `assemble_final` records `voiceover_duration_seconds`, `video_duration_seconds` and `audio_truncated`. Paid provider calls append receipt events to `video_project_events`: image submissions can resume from a stored task id, TTS reuses a completed audio digest and fails closed on an unreconciled attempt, and `GET /api/v1/video-projects/{id}/receipts` returns the usage ledger with provider task ids and input digests redacted. The settings API also exposes a Tencent MPS voice catalog that separates the verified TTS-L1 voice from system voices, whose compatibility is unknown until smoke-tested. Image steps fail closed with `IMAGE_PROVIDER_NOT_ENABLED` when no VOD AIGC credential is configured; TTS fails closed with `TTS_PROVIDER_NOT_CONFIGURED` or `TTS_VOICE_REQUIRED`. Steps can be skipped. The React routes `/video-projects` and `/video-projects/:projectId` provide the scene picker, polling step timeline, run/skip controls, gate decisions and final artifact preview. Fast mode has passed a real end-to-end run: gpt-5.5 draft, PixVerse C1 clip, ffmpeg final and gpt-5.5 audit, producing a 720x1280 three-second MP4.

The clip step writes an append-only `video.project.video_submit_attempted` event before the paid submit and a `video.project.video_submitted` event with the private provider task id after it. A retry resumes the stored task; an attempt without a task id fails closed with `VIDEO_SUBMIT_UNRECONCILED`. The API does not expose the provider task id. Image and TTS calls follow the same receipt pattern: image submissions resume from a stored task id, TTS reuses a completed audio digest and fails closed on an unreconciled attempt.

`GET /api/v1/video-scenes` exposes the scene input registry and step definitions; the React scene picker renders required text/list fields from it instead of duplicating labels. Project creation rejects missing non-asset inputs with `SCENE_INPUT_MISSING`; a step that declares an `asset_kind` fails closed with `SCENE_ASSET_REQUIRED` until the matching asset exists. `video_project_assets` stores controlled source-video and live-footage uploads under the project output root with SHA-256 and ffprobe metadata; the table is append-only, and the same project/kind/digest upload returns the existing asset. `video_analysis` extracts up to three ffmpeg keyframes and sends them to the text model as OpenAI-compatible image content. S4 `assemble_final` uses uploaded live footage as its clip; S3 can use source video as a remix base when the motion-control clip step is deliberately skipped. The real S2, S5, S3 and S4 loops all produced 720x1280 h264+aac artifacts with `audio_truncated=false`; S3's source-video base is not a motion-transfer result. A separate production S3 run on 2026-11-09 used the motion-control path with an official source video and motion reference and produced a 3.733-second 720x1280 h264+aac artifact; human review pass.

P1.6 adds server-owned captions and media quality facts. `assemble_final` builds an SRT from storyboard on-screen text or script voiceover, strips any model-written CTA/URL, appends the brand/CTA line once, and passes the SRT to `FfmpegMediaAssembler` for libass burn-in. S3 requires `product_url` and `cta_text`; S4 requires `brand_name` and accepts `cta_text`; S5's `vlog_strategy` requires exactly six product views. `assemble_final` records `has_subtitles`, `subtitle_path`, `subtitle_cue_count` and quality measurements from `volumedetect`, `silencedetect` and `blackdetect`; a failed measurement is recorded as unavailable rather than a pass. The `audit` step uses a strict verdict schema and reads the recorded facts. The React project page shows subtitle count, mean/max volume, silence and black-frame seconds.

P1.7 adds a review gate separate from execution. `GET /api/v1/video-projects/{id}/review` evaluates artifact presence and SHA-256, failed steps, duration tolerance, audio, audio truncation, subtitles, quality availability, peak level, silence ratio, black frames and receipt redaction. A silence ratio above 0.4 is a warning and above 0.8 is a failure. Fast mode is allowed to be silent: when it has no audio, the audio, subtitle, peak and silence checks are replaced by `fast_mode_silent`, while a fast-mode clip with audio is still checked. `POST` appends a human `pass`/`revise`/`reject` event; `pass` is blocked with `409 REVIEW_GATE_BLOCKED` when the technical verdict is `fail`. `GET .../review/bundle` returns the final MP4, SRT, contact sheet, review facts, redacted receipts and project snapshot in a temporary ZIP. The review projection and bundle strip provider task ids and input digests. P1.7b completed eight real-asset runs: S2 passed twice with approved product reference images; S5/S3/S4 warned only on silence ratio, with S3/S4 using internal revision-needed footage. operator recorded a human pass for all eight runs; technical warnings remain in the facts. Production S1-S6 later completed technical and human acceptance; S5/S4 retain silence warnings, S6 uses the silent fast-mode exception, and S3's 3.733-second motion-control output was accepted. Technical review and human pass are not publication, rights or commercial approval.

P1.4 adds project-level paid-call budgets. `usage_from_events` sums image count, video seconds, TTS characters and submit attempts from append-only `video_project_events`; resumed submissions with empty units are not double counted. Image, video and TTS steps check the budget after the unreconciled-attempt check and before recording a new paid submit. A cap hit raises `BUDGET_IMAGE_LIMIT`, `BUDGET_VIDEO_SECONDS_LIMIT`, `BUDGET_TTS_CHARACTERS_LIMIT` or `BUDGET_PAID_SUBMIT_LIMIT` and does not call the provider. `GET /api/v1/video-projects/{id}/budget` exposes usage, limits, remaining and exhausted; the React project page shows the four counters. Limits are usage units, not currency; provider costs remain unpriced.

`GET /api/v1/billing/summary?month=YYYY-MM` exposes Tencent Cloud monthly product totals through `DescribeBillSummaryByProduct` at `billing.tencentcloudapi.com`, reusing the `tencent_vod_aigc` credential and requiring the CAM permission `finance:DescribeBillSummaryByProduct` (`QcloudFinanceReadOnlyAccess`). Authorization failures map to `403 BILLING_PERMISSION_REQUIRED` without exposing the account UIN. The React `/billing` route renders product totals and the permission guidance. Billing is a monthly product summary, not project-level attribution; provider receipts remain usage-only with `estimated_cost=null` and `cost_basis="unpriced"` until a rate table or an approved allocation rule exists.

## Current boundary and future gates

The following are current implementation facts:

- Storyboard preflight re-reads the frozen selected/excluded fact contract and re-runs validation. A `ready` preflight can append one immutable `StoryboardVersion`; `StoryboardApprovalEvent` derives `unreviewed`/`approved`/`rejected`/`stale` with a live fact recheck.
- Storyboard preview returns typed shot cards and public image indices only. It performs no Provider call and cannot create a RenderJob.
- Creative Pattern definitions are versioned and frozen through generations, versions, Storyboards and exports.
- Creative Comparison Lab Phase 1 is implemented locally as a read-only projection; it has no external evidence connector, deployment or production acceptance.
- SV-Agent SV-101 is implemented locally as a pure domain kernel: immutable Task/Run values, a closed Run state machine, revision-pinned Goal Track, and one closed Primary Mechanism / Creative Dimension pair per routed Run.
- SV-Agent SV-102 is implemented locally as `0012_sv_agent_persistence`: 13 additive `sv_*` tables, a shared Task/ToolRun/Decision event sequence, append-only and current-head database guards, server-scoped command receipts, explicit Task revision CAS and a read-only factual replay adapter. The repository flushes only; its caller still owns transaction commit/rollback. Only Task create/revise/get and replay have an application-facing persistence seam in this batch.
- SV-Agent SV-103 is implemented locally as a closed internal read-tool layer. Six versioned typed tools wrap Product Truth, Pattern, Job, Script, Storyboard, and Creative Comparison application reads. Job/Script/Storyboard repository access stays behind dedicated application query facades; collection outputs are bounded and provider error details are not projected. A separate flush-only ToolRun journal records immutable intent, server-derived input digest and `pending -> running -> completed|failed|unavailable` events. Current-head writes fence revision, prior status and attempt token; successful terminal events retain the typed output digest. Negative evidence remains a completed typed `not_found` result with its queried subject reference. The caller still owns the transaction, and no public route or business write is enabled.
- SV-Agent SV-104A/B is implemented locally as a pure planning layer. A closed
  `sv-run-plan/v1` contract binds TaskBrief, catalog, route, FactScope and exact
  ApprovalRequest identity; the built-in six-mechanism catalog is digest-bound and explicitly
  `planning_only`. A pure evaluator rejects cross-scope or conflicting projections and returns
  stable blocked, approval, input, ready or complete decisions. `VERIFIED_HUMAN` is only an
  internal projection contract until the trusted adapter exists. This layer does not persist
  or execute plans, dispatch Tools, advance Run state, or create approvals.
  Planner outcomes are computed only after Task/Run, catalog, FactScope and all route evidence
  pass one authoritative-context stage; invalid authority input therefore cannot be masked by
  a missing or ambiguous route disposition.
- SV-Agent SV-105 is implemented locally as a pure independent next-gate reviewer. It accepts
  upstream canonical-validated artifact snapshots and independently checks their digest/common
  scope, derives the actual Control/Variant change, protects frozen context, audits selected and
  excluded Facts across visible claim surfaces, and applies required-versus-optional evidence
  semantics. Product-claim evidence must bind the same Product Snapshot and Fact as the current
  ReplicationContract, with the Fact still `confirmed` or `locked`; a generic Product Truth
  observation cannot support another Fact. It returns only `blocked`, `proceed_with_limits` or `ready_for_next_gate` with typed
  deterministic findings. It has no repository, database, network, Tool, state-transition or
  ApprovalEvent dependency.
- SV-Agent SV-201 is implemented locally as the first public read-only Native Shell projection.
  `GET /api/v1/sv-agent/tasks` reads at most 100 current Task/active Run heads from PostgreSQL,
  verifies the current TaskBrief digest and active Run's Task revision, resolves current-revision
  ApprovalRequests only through a complete digest-and-scope-matched DecisionEvent handle, and derives
  lane, count and gate kinds in one database statement,
  fails closed when Approval state and Run state drift in either direction, and returns a
  versioned, deterministically ordered projection with explicit reasons.
  Business blockers, missing input, technical failure, approval-record drift, active work,
  completed-with-limits, stopped and not-started states remain distinct. The React route
  `/sv-agent/tasks` renders that projection separately from bounded, versioned browser-local
  drafts. Browser storage denial or corruption degrades only the local draft section. The page
  and API are read-only and expose no Render, Publish or Ship action.
- SV-Agent SV-202 is implemented locally as a browser-local New Task brief. The React route
  `/sv-agent/tasks/new` captures goal, question, public reference, subject, delivery context,
  observation window, stop condition, claim scope and initial rights/child-safety states in a
  bounded versioned `sessionStorage` envelope. Brand Voice without product claims does not
  require a Product Snapshot candidate; any product-claim path does. The Inbox can reopen the
  same local draft, while denied or corrupt storage cannot mutate or mask PostgreSQL Tasks.
  This surface performs no reference fetch, API mutation, provider call, Run/Job start, Tool
  dispatch, Approval, Render or Publish action.
- SV-Agent SV-203 is implemented locally as a bounded read-only Mission Control. `GET
  /api/v1/sv-agent/tasks/{task_id}` starts from the PostgreSQL current Task/Run head and returns a
  versioned white-list projection. A RunPlan is current only when its row, closed payload, digest,
  current TaskBrief input, Task revision and Run revision agree. An Artifact is current only when
  one non-stale candidate passes the shared canonical contract and row-envelope binding and has an
  exact runtime-lineage link whose verification payload matches its canonical digest;
  missing, ambiguous, unverified or corrupt frontiers remain explicit.
  DecisionEvents must match the complete ApprovalRequest digest and Task/Run handle. ApprovalRequests
  and ToolRuns are bounded and stable, Task/Run heads are rechecked after the
  multi-query projection, and unsupported stage completion stays `unknown`. The React route
  `/sv-agent/tasks/:taskId` renders the seven-stage path, current evidence-backed bundle, blockers
  and next safe action. Its command composer is a browser-memory preview: it sends no mutation,
  stores no command, exposes no approval decision, and cannot recover without a verified receipt.
- SV-Agent SV-204 is implemented locally as a bounded read-only Evidence and Artifact workspace.
  `GET /api/v1/sv-agent/tasks/{task_id}/artifacts` uses the deployable canonical Pydantic contracts,
  one canonical content-digest algorithm plus full-chain semantic validation, database/payload
  digests, Task/Run-scoped direct refs, monotonic Run revisions,
  runtime-lineage verification and an acyclic dependency graph across the active Run's persisted
  revisions. It fails closed above 50 nodes, 200 edges or 100 lineage links and returns only
  allow-listed summaries; payloads, digests, locators, URLs, filesystem paths, credentials and
  private identifiers are not projected. ReplicationFinding details inherit source kinds and one
  unambiguous observation window only through declared ReferenceBundle lineage. Product Truth is
  available only from one current non-stale FactMap/ReplicationContract frontier whose claim scope,
  subject, selected Facts and excluded Facts agree and bind one exact Snapshot digest with selected
  `confirmed`/`locked` Facts; a closed `no_product_claims` frontier is
  explicitly out of scope. The Task/Run head is rechecked after Product Truth queries. Performance,
  Experiment and Asset stay independently unavailable because no reviewed runtime binding is
  connected. The React route `/sv-agent/tasks/:taskId/evidence` is GET-only, keeps missing states
  distinct and withholds Control/Variant navigation because the canonical artifacts do not yet
  provide typed immutable ScriptVersion roles.
- SV-Agent SV-205 is implemented locally as a bounded read-only Approval and Replay workspace.
  `GET /api/v1/sv-agent/tasks/{task_id}/replay` combines exact ApprovalRequest/DecisionEvent
  resolution with the shared Task/ToolRun/Decision event sequence, rebinds Plan, Artifact and
  Approval event handles to their immutable records, and rechecks the Task/Run head after the
  projection. Pending/decided and current/stale remain separate dimensions. Only allow-listed,
  bounded approval statements and safe audit metadata are returned; raw payloads, digests, actor
  refs, rationale and Approval/Artifact private identifiers are withheld. The existing route-bound
  Task/Run identity remains in the shell contract. The React route
  `/sv-agent/tasks/:taskId/approval-replay` shows version-bound cards and ordered factual replay but
  provides no decision control, mutation, Tool/provider call, render or publication action.
- SV-Agent SV-301 now has a bounded internal HumanApproval decision core for canonical
  ReplicationContract targets only. It requires an injected trusted-human verifier, exact
  Task/Run/Approval/Artifact bindings, an `awaiting_approval` Run and Artifact, one valid
  `approval.requested.v1` journal fact and the closed `artifact_digest` stale primitive. It writes
  one command receipt and one immutable DecisionEvent in the caller-owned transaction and leaves
  Task, Run, Artifact and ApprovalRequest unchanged. A short PostgreSQL `SHARE` lock freezes the
  Artifact version set while currentness is checked, and receipt replay must rebind the exact
  DecisionEvent. There is still no trusted host verifier implementation, Storyboard target resolver,
  public write route or browser decision control, so SV-301 remains open rather than becoming an
  active product capability.

The following remain future design gates, not implemented capabilities:

- SV-Agent durable Run/RunPlan orchestrator, command-receipt resume for tool invocation, trusted
  host actor/authorization adapter, Storyboard approval target resolver,
  Run/Artifact/runtime-lineage/reviewer writers, Policy workspace projection, and every public write
  route. The pure SV-104A/B planner, pure SV-105 reviewer, internal read ToolRun journal, read-only
  SV-201 Inbox, local-only SV-202 brief, read-only SV-203 Mission Control, read-only SV-204 Evidence
  and Artifact workspace, read-only SV-205 Approval and Replay workspace, and uncomposed SV-301
  decision core do not make those capabilities active.
- Immutable `ProviderRun` attempt/cost records separated from script artifacts.
- Structured render lexemes and attribute constraints for semantic visual exclusion.
- Video editing (`base_video`), keyframe assets, quote state, RenderJob orchestration, music and publishing. TokenHub text-to-video, first/last frame, reference media, Kling motion-control execution (production S3 technical pass on 2026-11-09, human review pass), Tencent Cloud VOD AIGC image generation and Tencent Cloud MPS TTS request mapping are implemented; the remaining follow-ups are not authorized or implemented by it.
- Implementation of the selected compare-bound Decision Brief. The Interface, missing-value, provenance, UX and rollback design is documented, but context-specific package schemas/validators and a public, separately bound, source-scoped Snapshot pilot still require separate approval. Private Experiment/Asset evidence additionally requires tenant, Brand Workspace membership, canonical Product Family/Model/Variant binding, RBAC, a safe materialized projection and migration/retention/audit design.
- A standalone Brand Insight Hub. It remains deferred until real non-comparison callers, canonical subject identity, permissions and at least two approved evidence planes exist.
