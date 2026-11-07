# SV-Agent — Evidence-First Viral Replication Agent

SV-Agent turns a viral-video brief into a reviewable chain of evidence, plans, scripts, storyboards and decisions. It is built on the FactFrame runtime, which keeps product facts, immutable versions and execution state traceable. Momcozy is the primary Brand Workspace; Oumomo clean-room experiments, the local Momcozy asset archive and scoped external performance reports supply separate evidence planes without becoming PostgreSQL business facts.

## Agent starts here

1. Read [`AGENTS.md`](AGENTS.md) for safety rules and task routing.
2. Read [`docs/architecture/project-layout.md`](docs/architecture/project-layout.md) for the Agent project map and CRAFT-inspired directory roles.
3. Read [`docs/product/sv-agent-native-agent-spec.md`](docs/product/sv-agent-native-agent-spec.md) for the product contract.
4. Read [`docs/product/sv-agent-implementation-tickets.md`](docs/product/sv-agent-implementation-tickets.md) for the active delivery ledger.
5. Run the checks in [`docs/development/testing.md`](docs/development/testing.md) before claiming completion.

The repository keeps executable code in `apps/`, migrations in `migrations/`, agent Skills and workflows in `.agents/`, research evidence in `docs/research/` and tracked `outputs/`, and public static experiences in `sites/`. This preserves existing imports and deployment paths while making each Agent-development role explicit.

## What is included

- Manual product input and public Schema.org Product import with multi-address DNS-pinned SSRF protection
- Evidence ledger with `proposed / confirmed / rejected / locked` facts
- Seven versioned creative patterns and 15/30/45-second script contracts
- Durable idempotent Jobs backed by PostgreSQL and executed by Celery
- Deterministic local provider and optional OpenAI-compatible strict JSON provider
- Structure, timeline, strict fact binding, server-owned creative-copy and prohibited-claim validation
- Database-enforced append-only snapshots/versions, field-level comparison and JSON/Markdown export
- Immutable storyboard review, deterministic zero-cost animatic preview and local approval events
- TokenHub-backed asynchronous video generation with five selected models, a PostgreSQL head plus append-only event ledger, SHA-256 media intake and ffprobe receipts; publishing remains disabled
- S1-S6 video project orchestration with real text, Tencent Cloud VOD AIGC images, first-frame video, Tencent Cloud MPS TTS and ffmpeg assembly execution, gate decisions and a React scene/project workspace
- Deterministic local Momcozy Aggregate Index over validated Asset Bundles, with explicit missing-evidence coverage
- Read-only Momcozy Private Gate with public synthetic CI and physically isolated local-library validation
- SV-Agent domain kernel plus local Task CAS, immutable journal schema, factual replay, a closed read-tool registry and pure typed plan evaluation; durable execution and public writes remain disabled
- React Web, FastAPI OpenAPI, Docker Compose, CI and Playwright E2E

## Quick start

Prerequisites: Docker Desktop/Engine with Compose. For host development also install Python 3.12, uv 0.11.14 and Node 22.12–22.x.

```bash
cp .env.example .env
docker compose -f infra/docker-compose.yml up -d --build
```

Open:

- Web: <http://localhost:5173>
- OpenAPI: <http://localhost:8000/docs>
- Liveness: <http://localhost:8000/health/live>
- Readiness: <http://localhost:8000/health/ready>

The default provider is deterministic and makes no external model request.

## Host development

```bash
docker compose -f infra/docker-compose.yml up -d postgres redis
uv sync --project apps/api --python 3.12 --all-extras --frozen
uv run --project apps/api python -m alembic -c apps/api/alembic.ini upgrade head
uv run --project apps/api uvicorn app.main:app --app-dir apps/api --reload
npm --prefix apps/web ci
npm --prefix apps/web run dev
uv run --project apps/api celery -A app.worker.celery_app:celery_app worker --loglevel=INFO
```

## Provider keys from the UI

Open <http://localhost:5173/settings/providers>. The page lists the shared provider matrix
(Tencent TokenHub, Tencent VOD relay, DeepSeek, OpenAI, Anthropic, poyo.ai, Seedance,
SiliconFlow and ElevenLabs). A saved key is
encrypted with `REM_CREDENTIAL_ENCRYPTION_KEY` and stored in PostgreSQL. The API only returns
`configured`, the last four characters and the source; it never returns the plaintext key.

Generate the encryption key once and keep it out of git:

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Then set it on the `api` and `worker` services. A saved UI credential wins over an environment
fallback. The script workflow reads `REM_SCRIPT_PROVIDER_KEY` (default `openai`) and falls back to
`REM_PROVIDER_API_KEY` when no UI credential exists.

The application has no login, session or account layer. Anyone with the URL can read pages and
create work. Set `REM_SETTINGS_WRITE_TOKEN` to require `X-Settings-Token` for provider mutations
while leaving reads open. Do not expose this deployment to the public internet without a network
boundary you control.

The adapter sends only the selected snapshot fields, confirmed/locked facts and creative
configuration. It does not send raw pages or unconfirmed facts.

## Verification

Start at [`docs/index.md`](docs/index.md). Use the complete commands and test architecture in [`docs/development/testing.md`](docs/development/testing.md); current component and data-flow decisions are in [`docs/architecture/system-overview.md`](docs/architecture/system-overview.md), the repository map is in [`docs/architecture/project-layout.md`](docs/architecture/project-layout.md), and the integrated Momcozy capability model is in [`docs/product/capability-model.md`](docs/product/capability-model.md).

## Safety and scope

The current system does not include accounts, billing, sales rankings or social publishing. It now includes TokenHub text-to-video generation, Tencent Cloud VOD AIGC image generation with a real first-frame chain, Tencent Cloud MPS TTS-L1 with a real 2.688-second smoke, and a controlled local artifact store. Kling motion control and broader TTS voice/quota coverage are not complete yet. A local Storyboard Approval is only a future quote gate, never permission to render or publish. A provider `succeeded` state is never content, rights, commercial or publication approval. URL import handles public structured product data only and deliberately rejects credentials, query strings, fragments and non-standard ports; blocked or incomplete pages fall back to manual entry. PostgreSQL—not Redis, research files, generated assets, capability graphs or model prose—determines visible business execution state.
