from __future__ import annotations

import io
import json
import zipfile
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.db.session import get_db_session
from app.adapters.db.video_project_models import VideoProjectRecord
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.identity.rate_limiter import InMemoryProvisioningRateLimiter
from app.adapters.media.ffmpeg_contact_sheet import FfmpegContactSheet
from app.api.routes import video_projects as video_project_routes
from app.application.video_project_executor import VideoProjectStepExecutor
from app.application.video_project_facts import verify_bound_facts_for_update
from app.application.video_project_journal import DbVideoProjectStepJournal
from app.application.video_projects import VideoProjectWorker
from app.domain.common.safe_projection import assert_safe_projection_value
from app.domain.video.projects import FactBindingMode, VideoProject, VideoProjectStatus
from app.domain.video.scenes import SceneKey, StepKey
from app.main import create_app
from app.ports.image_provider import ImageGenerationItem, ImageGenerationResult
from app.ports.media_assembly import MediaAssemblyRequest, MediaAssemblyResult
from app.ports.media_intake import DownloadedMedia, MediaProbeResult
from app.ports.media_quality import MediaQualityResult
from app.ports.text_provider import TextGenerationRequest, TextGenerationResult
from app.ports.tts_provider import TtsRequest, TtsResult
from app.ports.video_provider import VideoGenerationRequest, VideoSubmission, VideoTaskStatus
from app.settings import settings
from tests.helpers.local_oidc import LocalTestOidcIssuer
from tests.integration.api.conftest import (
    TEST_IDENTITY_HASH_KEY,
    TEST_RESOURCE_TICKET_SECRET,
    seed_bearer_identity,
)


class _NoopDispatcher:
    def __call__(self, _task_name: str, _project_id: UUID, _tenant_id: UUID | None = None) -> None:
        return None


class _CountingTextProvider:
    def __init__(self, payload_fn) -> None:
        self._payload_fn = payload_fn
        self.calls: list[TextGenerationRequest] = []

    async def generate(self, request: TextGenerationRequest) -> TextGenerationResult:
        self.calls.append(request)
        return TextGenerationResult(
            model="fake-text-v1",
            content=json.dumps(self._payload_fn(request), ensure_ascii=False),
        )


class _CountingTtsProvider:
    provider_label = "fake_tts"

    def __init__(self) -> None:
        self.calls: list[TtsRequest] = []

    async def synthesize(self, request: TtsRequest) -> TtsResult:
        self.calls.append(request)
        return TtsResult(
            model="fake-tts-v1",
            audio=b"fake-audio-bytes",
            mime_type="audio/mpeg",
            duration_seconds=2.0,
        )


class _CountingVideoProvider:
    provider_label = "fake_video"

    def __init__(self) -> None:
        self.submit_calls = 0

    async def submit(self, request: VideoGenerationRequest) -> VideoSubmission:
        self.submit_calls += 1
        return VideoSubmission(
            provider=self.provider_label,
            model=request.model,
            task_id="vid-1",
            state="queued",  # type: ignore[arg-type]
        )

    async def get_status(self, submission: VideoSubmission) -> VideoTaskStatus:
        raise AssertionError("get_status should not be called in this test")


class _StubIntake:
    async def download(self, _url: str, _dest: Path) -> DownloadedMedia:
        raise AssertionError("download should not be called")


class _StubProbe:
    async def probe(self, _media: DownloadedMedia) -> MediaProbeResult:
        return MediaProbeResult(
            duration_seconds=4.0,
            width=720,
            height=1280,
            video_codec="h264",
            has_audio=True,
        )


class _FakeAssembler:
    def __init__(self) -> None:
        self.calls = 0

    async def compose(self, request: MediaAssemblyRequest) -> MediaAssemblyResult:
        self.calls += 1
        request.output_path.parent.mkdir(parents=True, exist_ok=True)
        content = b"assembled-mp4-bytes"
        request.output_path.write_bytes(content)
        import hashlib

        return MediaAssemblyResult(
            path=request.output_path,
            sha256=hashlib.sha256(content).hexdigest(),
            size_bytes=len(content),
            duration_seconds=4.0,
            width=request.width,
            height=request.height,
            video_codec="h264",
            has_audio=True,
        )


class _FakeQualityProbe:
    async def measure(self, _path: Path) -> MediaQualityResult:
        return MediaQualityResult(
            mean_volume_db=-18.0,
            max_volume_db=-1.0,
            silence_seconds=0.1,
            black_seconds=0.0,
            has_audio=True,
        )


class _UnusedImageProvider:
    async def generate(self, _req: Any) -> ImageGenerationResult:
        return ImageGenerationResult(
            model="fake-img",
            items=[ImageGenerationItem(mime_type="image/png", data=b"png")],
        )


async def _create_product_with_facts(
    client: AsyncClient,
    *,
    confirm_first: bool = True,
    claim: str = "Heats water in 90 seconds",
    extra_unconfirmed_claim: str | None = None,
) -> dict[str, Any]:
    facts = [
        {
            "claim_type": "feature",
            "claim": claim,
            "value": {"seconds": 90},
            "evidence_excerpt": "Manual spec sheet line 4",
        }
    ]
    if extra_unconfirmed_claim is not None:
        facts.append(
            {
                "claim_type": "spec",
                "claim": extra_unconfirmed_claim,
                "value": {"note": "pending"},
                "evidence_excerpt": "Draft note",
            }
        )
    created = await client.post(
        "/api/v1/products",
        json={
            "title": "Demo Bottle Warmer",
            "description": "Portable bottle warmer",
            "facts": facts,
        },
    )
    assert created.status_code == 201
    body = created.json()
    if confirm_first:
        confirmed = await client.patch(
            f"/api/v1/products/{body['product_id']}/facts/{body['facts'][0]['id']}",
            json={"status": "confirmed"},
        )
        assert confirmed.status_code == 200
        body["facts"][0] = confirmed.json()
    return body


def _s1_brief() -> dict[str, Any]:
    return {
        "product_name": "Demo Bottle Warmer",
        "selling_points": ["Heats water in 90 seconds"],
        "usage_scene": "night feed",
        "tone": "warm",
        "duration_seconds": 4,
    }


def _strip_request_id(payload: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in payload.items() if k != "request_id"}


async def test_s1_requires_confirmed_fact_binding_and_fast_supports_exempt(
    client: AsyncClient,
) -> None:
    # S1 without binding is rejected.
    missing = await client.post(
        "/api/v1/video-projects",
        json={
            "scene_key": "product_direct",
            "title": "Unbound S1",
            "brief": _s1_brief(),
        },
    )
    assert missing.status_code == 422
    assert missing.json()["code"] == "FACT_BINDING_REQUIRED"

    # Product with only proposed facts cannot be bound.
    unconfirmed_product = await _create_product_with_facts(client, confirm_first=False)
    snapshots = await client.get(
        f"/api/v1/products/{unconfirmed_product['product_id']}/snapshots"
    )
    assert snapshots.status_code == 200
    assert snapshots.json()[0]["eligible_fact_count"] == 0

    not_ready = await client.post(
        "/api/v1/video-projects",
        json={
            "scene_key": "product_direct",
            "title": "Unconfirmed S1",
            "product_id": unconfirmed_product["product_id"],
            "fact_snapshot_id": unconfirmed_product["snapshot"]["id"],
            "brief": _s1_brief(),
        },
    )
    assert not_ready.status_code == 422
    assert not_ready.json()["code"] == "FACT_SNAPSHOT_NOT_READY"

    # Partial binding (only product_id) is rejected.
    partial = await client.post(
        "/api/v1/video-projects",
        json={
            "scene_key": "fast_mode",
            "title": "Partial FAST",
            "product_id": unconfirmed_product["product_id"],
            "brief": {"prompt": "Minimalist kitchen morning"},
        },
    )
    assert partial.status_code == 422
    assert partial.json()["code"] == "FACT_BINDING_REQUIRED"

    # FAST without binding succeeds in exempt mode.
    exempt_fast = await client.post(
        "/api/v1/video-projects",
        json={
            "scene_key": "fast_mode",
            "title": "Exempt FAST",
            "brief": {"prompt": "Minimalist kitchen morning"},
        },
    )
    assert exempt_fast.status_code == 201
    assert exempt_fast.json()["fact_binding_mode"] == "exempt"
    assert exempt_fast.json()["product_id"] is None
    assert exempt_fast.json()["fact_snapshot_id"] is None

    # Confirmed product allows S1 creation and snapshots endpoint reflects eligible count.
    ready = await _create_product_with_facts(client, confirm_first=True)
    ready_snaps = await client.get(f"/api/v1/products/{ready['product_id']}/snapshots")
    assert ready_snaps.status_code == 200
    assert ready_snaps.json()[0]["eligible_fact_count"] == 1
    assert ready_snaps.json()[0]["confirmed_fact_count"] == 1

    bound_s1 = await client.post(
        "/api/v1/video-projects",
        json={
            "scene_key": "product_direct",
            "title": "Bound S1",
            "product_id": ready["product_id"],
            "fact_snapshot_id": ready["snapshot"]["id"],
            "brief": _s1_brief(),
        },
    )
    assert bound_s1.status_code == 201
    body = bound_s1.json()
    assert body["fact_binding_mode"] == "bound"
    assert body["product_id"] == ready["product_id"]
    assert body["fact_snapshot_id"] == ready["snapshot"]["id"]
    assert body["selected_fact_ids"] == [ready["facts"][0]["id"]]


@pytest.mark.no_test_tenant_scope
async def test_cross_tenant_fact_binding_returns_identical_404_without_probing(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_a = UUID("aaaa1000-0000-4000-8000-00000000000a")
    tenant_b = UUID("bbbb1000-0000-4000-8000-00000000000b")
    billing_a = UUID("aaaa1000-0000-4000-8000-00000000001a")
    billing_b = UUID("bbbb1000-0000-4000-8000-00000000001b")
    oidc_issuer = LocalTestOidcIssuer()
    hash_key = TEST_IDENTITY_HASH_KEY.encode("utf-8")

    for tid, bid, uid, sub, email, name in (
        (tenant_a, billing_a, "usr-m27-a", "sub-m27-a", "m27-a@example.test", "M2-7 Tenant A"),
        (tenant_b, billing_b, "usr-m27-b", "sub-m27-b", "m27-b@example.test", "M2-7 Tenant B"),
    ):
        await seed_bearer_identity(
            db_session,
            tenant_id=tid,
            billing_account_id=bid,
            user_id=uid,
            issuer=oidc_issuer.issuer,
            subject=sub,
            email=email,
            role="owner",
            hash_key=hash_key,
            tenant_name=name,
        )
    await db_session.flush()

    monkeypatch.setattr(settings, "environment", "test")
    monkeypatch.setattr(settings, "break_glass_access_enabled", False)
    monkeypatch.setattr(settings, "sage_desktop_oidc_issuer", oidc_issuer.issuer)
    monkeypatch.setattr(settings, "sage_desktop_oidc_jwks_uri", oidc_issuer.jwks_uri)
    monkeypatch.setattr(settings, "sage_desktop_oidc_audience", oidc_issuer.audience)
    monkeypatch.setattr(settings, "sage_desktop_oidc_client_id", None)
    monkeypatch.setattr(settings, "sage_governance_write_transition_enabled", False)
    monkeypatch.setattr(settings, "identity_hash_key", SecretStr(TEST_IDENTITY_HASH_KEY))
    monkeypatch.setattr(
        settings,
        "resource_ticket_secret",
        SecretStr(TEST_RESOURCE_TICKET_SECRET),
    )
    monkeypatch.setattr(settings, "resource_ticket_secret_previous", None)
    monkeypatch.setattr(settings, "access_token", None)
    monkeypatch.setattr(settings, "access_token_previous", None)
    monkeypatch.setattr(settings, "access_token_tenant_id", None)
    monkeypatch.setattr(settings, "access_token_tenant_map", None)

    app = create_app()
    app.state.jwks_client = oidc_issuer.build_jwks_client()
    app.state.provisioning_rate_limiter = InMemoryProvisioningRateLimiter()
    request_session_factory = async_sessionmaker(
        bind=db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )

    async def override_session() -> AsyncIterator[AsyncSession]:
        async with request_session_factory() as request_session:
            yield request_session

    app.dependency_overrides[get_db_session] = override_session

    headers_a = {
        "Authorization": f"Bearer {oidc_issuer.sign(sub='sub-m27-a', email='m27-a@example.test', email_verified=True)}",
        "X-Billing-Account": str(billing_a),
    }
    headers_b = {
        "Authorization": f"Bearer {oidc_issuer.sign(sub='sub-m27-b', email='m27-b@example.test', email_verified=True)}",
        "X-Billing-Account": str(billing_b),
    }

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as bearer_client:
        created_b = await bearer_client.post(
            "/api/v1/products",
            headers=headers_b,
            json={
                "title": "Tenant B Product",
                "description": "Owned by B",
                "facts": [
                    {
                        "claim_type": "feature",
                        "claim": "Secret B claim",
                        "value": {"secret": True},
                        "evidence_excerpt": "Spec",
                    }
                ],
            },
        )
        assert created_b.status_code == 201
        b_body = created_b.json()
        b_product = b_body["product_id"]
        b_snapshot = b_body["snapshot"]["id"]
        b_fact = b_body["facts"][0]["id"]

        confirm_b = await bearer_client.patch(
            f"/api/v1/products/{b_product}/facts/{b_fact}",
            headers=headers_b,
            json={"status": "confirmed"},
        )
        assert confirm_b.status_code == 200

        snaps_b = await bearer_client.get(
            f"/api/v1/products/{b_product}/snapshots",
            headers=headers_b,
        )
        assert snaps_b.status_code == 200
        assert snaps_b.json()[0]["eligible_fact_count"] == 1

        random_id = str(uuid4())
        random_snap = str(uuid4())
        missing_resp = await bearer_client.post(
            "/api/v1/video-projects",
            headers=headers_a,
            json={
                "scene_key": "product_direct",
                "title": "Probe random",
                "product_id": random_id,
                "fact_snapshot_id": random_snap,
                "brief": _s1_brief(),
            },
        )
        cross_resp = await bearer_client.post(
            "/api/v1/video-projects",
            headers=headers_a,
            json={
                "scene_key": "product_direct",
                "title": "Probe tenant B",
                "product_id": b_product,
                "fact_snapshot_id": b_snapshot,
                "brief": _s1_brief(),
            },
        )
        assert missing_resp.status_code == 404
        assert cross_resp.status_code == 404
        assert _strip_request_id(cross_resp.json()) == _strip_request_id(missing_resp.json())

        # Cross-tenant snapshots endpoint also returns identical 404.
        snap_missing = await bearer_client.get(
            f"/api/v1/products/{random_id}/snapshots",
            headers=headers_a,
        )
        snap_cross = await bearer_client.get(
            f"/api/v1/products/{b_product}/snapshots",
            headers=headers_a,
        )
        assert snap_missing.status_code == 404
        assert snap_cross.status_code == 404
        assert _strip_request_id(snap_cross.json()) == _strip_request_id(snap_missing.json())


async def test_degraded_fact_blocks_run_next_and_worker_with_zero_paid_submits(
    client: AsyncClient,
    db_session: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(video_project_routes, "dispatch_video_project_step", _NoopDispatcher())
    product = await _create_product_with_facts(client, confirm_first=True)
    product_id = product["product_id"]
    snapshot_id = product["snapshot"]["id"]
    fact_id = product["facts"][0]["id"]

    created = await client.post(
        "/api/v1/video-projects",
        json={
            "scene_key": "product_direct",
            "title": "Degrade Test",
            "product_id": product_id,
            "fact_snapshot_id": snapshot_id,
            "brief": _s1_brief(),
        },
    )
    assert created.status_code == 201
    project_id = UUID(created.json()["id"])

    # Downgrade fact confirmed -> rejected.
    downgraded = await client.patch(
        f"/api/v1/products/{product_id}/facts/{fact_id}",
        json={"status": "rejected"},
    )
    assert downgraded.status_code == 200

    # Checkpoint A: run-next rejects with 409 FACT_STATE_DEGRADED and writes no outbox.
    run_resp = await client.post(f"/api/v1/video-projects/{project_id}/run-next")
    assert run_resp.status_code == 409
    assert run_resp.json()["code"] == "FACT_STATE_DEGRADED"
    assert f"/products/{product_id}" in run_resp.json()["detail"]

    # Checkpoint B: even if a step is already RUNNING (e.g., queued before downgrade),
    # Worker re-verifies under row lock BEFORE calling any paid provider.
    repo = VideoProjectRepository(db_session)
    proj = await repo.get_for_update(project_id)
    assert proj is not None
    await repo.save(proj.start_current_step())
    await db_session.flush()

    text_provider = _CountingTextProvider(lambda _req: {"summary": "x", "items": [], "notes": ""})
    video_provider = _CountingVideoProvider()
    tts_provider = _CountingTtsProvider()

    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def _shared_session_cm():
        yield db_session

    async def _fact_loader(target: VideoProject):
        return await verify_bound_facts_for_update(db_session, target)

    # Use a savepoint-aware factory on the test connection so outer rollback still sees rows.
    class _SingleSessionFactory:
        def __call__(self):
            return _shared_session_cm()

    class _NestedTxSession:
        def __init__(self, inner: AsyncSession) -> None:
            self._inner = inner

        def __getattr__(self, name: str) -> Any:
            return getattr(self._inner, name)

        def begin(self):
            return self._inner.begin_nested()

    @asynccontextmanager
    async def _nested_cm():
        yield _NestedTxSession(db_session)

    class _NestedFactory:
        def __call__(self):
            return _nested_cm()

    nested_factory: Any = _NestedFactory()
    executor = VideoProjectStepExecutor(
        text_provider=text_provider,
        video_provider=video_provider,
        tts_provider=tts_provider,
        intake=_StubIntake(),  # type: ignore[arg-type]
        probe=_StubProbe(),
        assembler=_FakeAssembler(),
        journal=DbVideoProjectStepJournal(nested_factory),
        output_root=tmp_path,
        fact_loader=_fact_loader,
    )
    result = await VideoProjectWorker(nested_factory, executor).execute_current(project_id)
    assert result.status is VideoProjectStatus.FAILED
    assert result.steps[0].error_code == "FACT_STATE_DEGRADED"
    assert result.steps[0].output is not None
    assert result.steps[0].output["fact_gate"]["findings"][0]["missing_fact_id"] == fact_id
    assert result.steps[0].output["fact_gate"]["findings"][0]["missing_fact_status"] == "rejected"
    assert len(text_provider.calls) == 0
    assert video_provider.submit_calls == 0
    assert len(tts_provider.calls) == 0


async def test_fact_gate_blocks_script_voiceover_and_subtitle_and_full_traceability_bundle(
    client: AsyncClient,
    db_session: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(video_project_routes.settings, "video_project_output_dir", str(tmp_path))

    async def _fake_contact_sheet(
        self: FfmpegContactSheet, _video: Path, output_path: Path
    ) -> Path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"jpeg")
        return output_path

    monkeypatch.setattr(FfmpegContactSheet, "create", _fake_contact_sheet)

    product = await _create_product_with_facts(
        client,
        confirm_first=True,
        claim="Heats water in 90 seconds",
        extra_unconfirmed_claim="Battery lasts 14 days",
    )
    product_id = product["product_id"]
    snapshot_id = product["snapshot"]["id"]
    confirmed_id = product["facts"][0]["id"]
    unconfirmed_id = product["facts"][1]["id"]

    created = await client.post(
        "/api/v1/video-projects",
        json={
            "scene_key": "product_direct",
            "title": "Traceability E2E",
            "product_id": product_id,
            "fact_snapshot_id": snapshot_id,
            "brief": {**_s1_brief(), "voice_id": "voice-1"},
        },
    )
    assert created.status_code == 201
    project_id = UUID(created.json()["id"])

    from contextlib import asynccontextmanager

    class _NestedTxSession:
        def __init__(self, inner: AsyncSession) -> None:
            self._inner = inner

        def __getattr__(self, name: str) -> Any:
            return getattr(self._inner, name)

        def begin(self):
            return self._inner.begin_nested()

    @asynccontextmanager
    async def _nested_cm():
        yield _NestedTxSession(db_session)

    class _NestedFactory:
        def __call__(self):
            return _nested_cm()

    session_factory: Any = _NestedFactory()

    async def _fact_loader(target: VideoProject):
        async with session_factory() as fact_session, fact_session.begin():
            return await verify_bound_facts_for_update(fact_session, target)

    # Move project to SCRIPTS step (index 1) and verify unconfirmed parameter is blocked.
    repo = VideoProjectRepository(db_session)
    proj = await repo.get_for_update(project_id)
    assert proj is not None
    proj = proj.skip_current_step("test setup")
    await repo.save(proj)
    proj = proj.start_current_step()
    await repo.save(proj)

    bad_text = _CountingTextProvider(
        lambda _req: {
            "voiceover": "Battery lasts 14 days",
            "shots": [
                {
                    "index": 1,
                    "duration_seconds": 4.0,
                    "visual": "Warmer on table",
                    "voiceover": "Battery lasts 14 days",
                    "product_claims": ["Battery lasts 14 days"],
                    "supported_fact_ids": [unconfirmed_id],
                }
            ],
            "summary": "demo",
            "items": [],
            "notes": "",
        }
    )
    tts_provider = _CountingTtsProvider()
    assembler = _FakeAssembler()
    worker_bad = VideoProjectWorker(
        session_factory,
        VideoProjectStepExecutor(
            text_provider=bad_text,
            video_provider=_CountingVideoProvider(),
            tts_provider=tts_provider,
            intake=_StubIntake(),  # type: ignore[arg-type]
            probe=_StubProbe(),
            assembler=assembler,
            journal=DbVideoProjectStepJournal(session_factory),
            output_root=tmp_path,
            fact_loader=_fact_loader,
        ),
    )
    blocked_script = await worker_bad.execute_current(project_id)
    assert blocked_script.status is VideoProjectStatus.FAILED
    assert blocked_script.steps[1].error_code == "FACT_GATE_BLOCKED"
    findings = blocked_script.steps[1].output["fact_gate"]["findings"]  # type: ignore[index]
    assert any(f["missing_fact_id"] == unconfirmed_id for f in findings)
    assert any(f["missing_fact_status"] == "proposed" for f in findings)

    # Retry SCRIPTS with exact confirmed fact -> passes!
    good_text = _CountingTextProvider(
        lambda _req: {
            "voiceover": "Heats water in 90 seconds",
            "shots": [
                {
                    "index": 1,
                    "duration_seconds": 4.0,
                    "visual": "Warmer steaming",
                    "voiceover": "Heats water in 90 seconds",
                    "product_claims": ["Heats water in 90 seconds"],
                    "supported_fact_ids": [confirmed_id],
                }
            ],
            "summary": "demo",
            "items": [],
            "notes": "",
        }
    )
    proj = await repo.get_for_update(project_id)
    assert proj is not None
    proj = proj.retry_failed_step()
    await repo.save(proj)
    proj = proj.start_current_step()
    await repo.save(proj)

    worker_good = VideoProjectWorker(
        session_factory,
        VideoProjectStepExecutor(
            text_provider=good_text,
            video_provider=_CountingVideoProvider(),
            tts_provider=tts_provider,
            intake=_StubIntake(),  # type: ignore[arg-type]
            probe=_StubProbe(),
            assembler=assembler,
            quality_probe=_FakeQualityProbe(),
            journal=DbVideoProjectStepJournal(session_factory),
            output_root=tmp_path,
            fact_loader=_fact_loader,
        ),
    )
    after_script = await worker_good.execute_current(project_id)
    assert after_script.status is VideoProjectStatus.AWAITING_APPROVAL
    assert after_script.steps[1].output["fact_gate"]["passed"] is True  # type: ignore[index]

    # Approve script gate and fast-forward to TTS_AUDIO (index 8).
    proj = await repo.get_for_update(project_id)
    assert proj is not None
    proj = proj.approve_current_gate(decision="approved", rationale="ok")
    await repo.save(proj)
    while proj.current_step is not None and proj.current_step.key is not StepKey.TTS_AUDIO:
        proj = proj.skip_current_step("test setup")
        await repo.save(proj)
    # Inject unconfirmed voiceover override via brief to test TTS gate!
    proj = proj.update_brief({"voiceover": "Battery lasts 14 days"})
    await repo.save(proj)
    proj = proj.start_current_step()
    await repo.save(proj)

    blocked_tts = await worker_good.execute_current(project_id)
    assert blocked_tts.status is VideoProjectStatus.FAILED
    assert blocked_tts.steps[8].error_code == "FACT_GATE_BLOCKED"
    assert len(tts_provider.calls) == 0  # Zero paid TTS call!

    # Fix brief override and run TTS -> passes!
    proj = await repo.get_for_update(project_id)
    assert proj is not None
    proj = proj.retry_failed_step()
    await repo.save(proj)
    clean_brief = dict(proj.brief)
    clean_brief["voiceover"] = "Heats water in 90 seconds"
    from dataclasses import replace

    proj = replace(proj, brief=clean_brief, revision=proj.revision + 1)
    await repo.save(proj)
    proj = proj.start_current_step()
    await repo.save(proj)

    after_tts = await worker_good.execute_current(project_id)
    assert after_tts.steps[8].status.value == "completed"
    assert len(tts_provider.calls) == 1

    # Skip THUMBNAIL_IMAGES and prepare ASSEMBLE_FINAL with a fake clip on disk.
    clip_dir = tmp_path / str(project_id) / "clips"
    clip_dir.mkdir(parents=True, exist_ok=True)
    clip_file = clip_dir / "seedance_clips.mp4"
    clip_file.write_bytes(b"fake-clip")

    # First inject an unconfirmed parameter into script shot on_screen_text to verify
    # the subtitle gate intercepts BEFORE writing SRT or invoking FFmpeg.
    proj = await repo.get_for_update(project_id)
    assert proj is not None
    proj = proj.skip_current_step("test setup")  # skip thumbnails
    await repo.save(proj)
    steps = list(proj.steps)
    steps[7] = VideoProjectStep_with_clip(steps[7], str(clip_file.relative_to(tmp_path)))
    bad_script_out = json.loads(json.dumps(steps[1].output))
    bad_script_out["data"]["shots"][0]["on_screen_text"] = "Battery lasts 14 days"
    steps[1] = replace(steps[1], output=bad_script_out)
    proj = replace(proj, steps=tuple(steps)).start_current_step()
    await repo.save(proj)

    blocked_sub = await worker_good.execute_current(project_id)
    assert blocked_sub.status is VideoProjectStatus.FAILED
    assert blocked_sub.steps[10].error_code == "FACT_GATE_BLOCKED"
    sub_gate = blocked_sub.steps[10].output["fact_gate"]  # type: ignore[index]
    assert sub_gate["stage"] == "subtitle"
    assert sub_gate["findings"][0]["offending_text"] == "Battery lasts 14 days"
    assert sub_gate["findings"][0]["missing_fact_id"] == unconfirmed_id
    assert assembler.calls == 0

    # Restore bound subtitle claim and retry ASSEMBLE_FINAL -> passes!
    proj = await repo.get_for_update(project_id)
    assert proj is not None
    proj = proj.retry_failed_step()
    await repo.save(proj)
    steps = list(proj.steps)
    good_script_out = json.loads(json.dumps(steps[1].output))
    good_script_out["data"]["shots"][0].pop("on_screen_text", None)
    steps[1] = replace(steps[1], output=good_script_out)
    proj = replace(proj, steps=tuple(steps), revision=proj.revision + 1)
    await repo.save(proj)
    proj = proj.start_current_step()
    await repo.save(proj)

    after_assemble = await worker_good.execute_current(project_id)
    assert after_assemble.steps[10].status.value == "completed"
    assert after_assemble.steps[10].output["fact_gate"]["passed"] is True  # type: ignore[index]
    assert assembler.calls == 1

    # Review & bundle contain fact_snapshot_id + per-claim fact IDs and pass M1-6 screening!
    review = await client.get(f"/api/v1/video-projects/{project_id}/review")
    assert review.status_code == 200
    rbody = review.json()
    assert rbody["fact_snapshot_id"] == snapshot_id
    assert rbody["fact_binding_mode"] == "bound"
    claims = rbody["fact_traceability"]["claims"]
    assert {c["stage"] for c in claims} == {"script", "voiceover", "subtitle"}
    assert all(c["fact_id"] == confirmed_id for c in claims)
    assert all(c["fact_snapshot_id"] == snapshot_id for c in claims)

    bundle = await client.get(f"/api/v1/video-projects/{project_id}/review/bundle")
    assert bundle.status_code == 200
    with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
        assert set(archive.namelist()) == {
            "final.mp4",
            "captions.srt",
            "contact-sheet.jpg",
            "review.json",
            "receipts.json",
            "project.json",
        }
        review_json = json.loads(archive.read("review.json"))
        project_json = json.loads(archive.read("project.json"))
        assert review_json["fact_snapshot_id"] == snapshot_id
        assert project_json["fact_snapshot_id"] == snapshot_id
        assert project_json["fact_binding_mode"] == "bound"
        assert {c["stage"] for c in review_json["fact_traceability"]["claims"]} == {
            "script",
            "voiceover",
            "subtitle",
        }
        assert_safe_projection_value(review_json)
        assert_safe_projection_value(project_json)


def VideoProjectStep_with_clip(step: Any, storage_path: str) -> Any:
    from dataclasses import replace

    from app.domain.video.projects import VideoStepStatus

    return replace(
        step,
        status=VideoStepStatus.COMPLETED,
        output={
            "step": "seedance_clips",
            "data": {
                "storage_path": storage_path,
                "duration_seconds": 4.0,
            },
        },
    )


async def test_legacy_unbound_runs_and_binding_columns_immutable_via_repo_and_patch(
    client: AsyncClient,
    db_session: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(video_project_routes, "dispatch_video_project_step", _NoopDispatcher())
    monkeypatch.setattr(video_project_routes.settings, "video_project_output_dir", str(tmp_path))

    # 1. Insert a legacy_unbound S1 row directly (simulating pre-0026 project).
    legacy_id = uuid4()
    now = datetime.now(UTC)
    legacy = VideoProject(
        id=legacy_id,
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="Legacy Pre-M2-7 S1",
        brief=_s1_brief(),
        status=VideoProjectStatus.DRAFT,
        steps=VideoProject.create(
            scene=SceneKey.S1_PRODUCT_DIRECT,
            title="Legacy Pre-M2-7 S1",
            brief=_s1_brief(),
        ).steps,
        current_step_index=0,
        revision=1,
        created_at=now,
        updated_at=now,
        fact_binding_mode=FactBindingMode.LEGACY_UNBOUND,
    )
    repo = VideoProjectRepository(db_session)
    await repo.add(legacy)

    # Can open, run-next (not blocked by fact gate), and review/bundle explicitly marks legacy_unbound.
    async def _fake_contact_sheet(
        self: FfmpegContactSheet, _video: Path, output_path: Path
    ) -> Path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"jpeg")
        return output_path

    monkeypatch.setattr(FfmpegContactSheet, "create", _fake_contact_sheet)
    fetched = await client.get(f"/api/v1/video-projects/{legacy_id}")
    assert fetched.status_code == 200
    assert fetched.json()["fact_binding_mode"] == "legacy_unbound"

    review = await client.get(f"/api/v1/video-projects/{legacy_id}/review")
    assert review.status_code == 200
    assert review.json()["fact_binding_mode"] == "legacy_unbound"
    assert review.json()["fact_traceability"]["binding_mode"] == "legacy_unbound"
    assert review.json()["fact_traceability"]["fact_snapshot_id"] is None

    # Duplicating legacy S1 without providing new binding is rejected.
    dup_fail = await client.post(f"/api/v1/video-projects/{legacy_id}/duplicate")
    assert dup_fail.status_code == 422
    assert dup_fail.json()["code"] == "FACT_BINDING_REQUIRED"

    # PATCH /brief rejects top-level binding fields (extra="forbid").
    bad_patch = await client.patch(
        f"/api/v1/video-projects/{legacy_id}/brief",
        json={"brief": {"tone": "calm"}, "fact_binding_mode": "exempt"},
    )
    assert bad_patch.status_code == 422

    # run-next on legacy_unbound S1 succeeds (not blocked by new fact gate).
    legacy_run = await client.post(f"/api/v1/video-projects/{legacy_id}/run-next")
    assert legacy_run.status_code == 202
    assert legacy_run.json()["status"] == "running"

    # Bundle export explicitly marks legacy_unbound in both review.json and project.json.
    import hashlib

    legacy_artifact = tmp_path / str(legacy_id) / "final.mp4"
    legacy_artifact.parent.mkdir(parents=True, exist_ok=True)
    legacy_artifact.write_bytes(b"legacy-mp4")
    loaded_legacy = await repo.get_for_update(legacy_id)
    assert loaded_legacy is not None
    from dataclasses import replace as _replace

    lsteps = list(loaded_legacy.steps)
    lsteps[10] = _replace(
        lsteps[10],
        output={
            "step": "assemble_final",
            "data": {
                "storage_path": str(legacy_artifact.relative_to(tmp_path)),
                "sha256": hashlib.sha256(b"legacy-mp4").hexdigest(),
            },
        },
    )
    await repo.save(
        _replace(loaded_legacy, steps=tuple(lsteps), revision=loaded_legacy.revision + 1)
    )
    legacy_bundle = await client.get(f"/api/v1/video-projects/{legacy_id}/review/bundle")
    assert legacy_bundle.status_code == 200
    with zipfile.ZipFile(io.BytesIO(legacy_bundle.content)) as archive:
        l_review = json.loads(archive.read("review.json"))
        l_project = json.loads(archive.read("project.json"))
        assert l_review["fact_binding_mode"] == "legacy_unbound"
        assert l_review["fact_traceability"]["binding_mode"] == "legacy_unbound"
        assert l_project["fact_binding_mode"] == "legacy_unbound"
        assert_safe_projection_value(l_review)
        assert_safe_projection_value(l_project)

    # 2. repo.save() and repo.save_with_lease() do not alter the 5 binding columns.
    product = await _create_product_with_facts(client, confirm_first=True)
    bound_resp = await client.post(
        "/api/v1/video-projects",
        json={
            "scene_key": "product_direct",
            "title": "Immutable Test",
            "product_id": product["product_id"],
            "fact_snapshot_id": product["snapshot"]["id"],
            "brief": _s1_brief(),
        },
    )
    assert bound_resp.status_code == 201
    bound_id = UUID(bound_resp.json()["id"])

    loaded = await repo.get_for_update(bound_id)
    assert loaded is not None
    from dataclasses import replace

    tampered = replace(
        loaded,
        title="Renamed Title",
        revision=loaded.revision + 1,
        product_id=None,
        fact_snapshot_id=None,
        fact_binding_mode=FactBindingMode.LEGACY_UNBOUND,
        selected_fact_ids=(),
    )
    await repo.save(tampered)
    reloaded = await repo.get(bound_id)
    assert reloaded is not None
    assert reloaded.title == "Renamed Title"
    assert reloaded.fact_binding_mode is FactBindingMode.BOUND
    assert str(reloaded.fact_snapshot_id) == product["snapshot"]["id"]

    # save_with_lease() also leaves binding columns intact.
    lease_tok = uuid4()
    leased, acquired = await repo.acquire_execution_lease(
        bound_id, lease_token=lease_tok, ttl_seconds=60
    )
    # Put project into RUNNING briefly so lease can be acquired.
    if not acquired:
        started_proj = reloaded.start_current_step()
        await repo.save(started_proj)
        leased, acquired = await repo.acquire_execution_lease(
            bound_id, lease_token=lease_tok, ttl_seconds=60
        )
    assert acquired and leased is not None
    tampered2 = replace(
        leased,
        title="Renamed With Lease",
        revision=leased.revision + 1,
        product_id=None,
        fact_snapshot_id=None,
        fact_binding_mode=FactBindingMode.EXEMPT,
        selected_fact_ids=(),
    )
    assert await repo.save_with_lease(tampered2, lease_token=lease_tok) is True
    reloaded2 = await repo.get(bound_id)
    assert reloaded2 is not None
    assert reloaded2.title == "Renamed With Lease"
    assert reloaded2.fact_binding_mode is FactBindingMode.BOUND
    assert str(reloaded2.product_id) == product["product_id"]

    # Direct SQL UPDATE hits the immutable trigger.
    with pytest.raises(DBAPIError, match="immutable"):
        await db_session.execute(
            text("UPDATE video_projects SET fact_binding_mode = 'exempt' WHERE id = :id"),
            {"id": bound_id},
        )
    # Wait: ensure caller transaction stays clean via rollback after expected error.
    await db_session.rollback()
    row = await db_session.get(VideoProjectRecord, bound_id)
    assert row is None or row.fact_binding_mode == "bound"
