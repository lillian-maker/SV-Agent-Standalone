from __future__ import annotations

import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse
from uuid import UUID, uuid4

import httpx
import pytest

from app.adapters.connectors.ssrf import SsrfGuard
from app.adapters.storage.object_store import CosHttpObjectStore, DualWriteObjectStore
from app.application.video_project_executor import StepBlocked, VideoProjectStepExecutor
from app.domain.video.contracts import VideoTaskState
from app.domain.video.projects import (
    VideoProject,
    VideoProjectStatus,
    VideoProjectStep,
    VideoStepStatus,
)
from app.domain.video.scenes import SceneKey, StepKey
from app.ports.media_intake import DownloadedMedia, MediaProbeResult
from app.ports.video_project_journal import VideoSubmitReservation
from app.ports.video_provider import (
    VideoGenerationRequest,
    VideoSubmission,
    VideoTaskStatus,
)

TENANT_A = UUID("aaaa2000-0000-4000-8000-00000000000a")
TENANT_B = UUID("bbbb2000-0000-4000-8000-00000000000b")


class _PublicResolver:
    async def resolve(self, host: str) -> tuple[str, ...]:
        return ("93.184.216.34",)


def _cos_store(
    tmp_path: Path,
    *,
    prefix: str = "product-video-workbench/media",
    legacy_read_prefixes: tuple[str, ...] = ("sv-agent/prod/media",),
    client: httpx.AsyncClient | None = None,
) -> DualWriteObjectStore:
    remote = CosHttpObjectStore(
        bucket="demo-1250000000",
        region="ap-singapore",
        secret_id="AKIDtest",
        secret_key="secret-key",
        prefix=prefix,
        legacy_read_prefixes=legacy_read_prefixes,
        default_presign_ttl_seconds=900,
        client=client,
    )
    return DualWriteObjectStore(tmp_path, remote=remote)


def _make_s3_project(
    brief: dict[str, Any],
    *,
    project_id: UUID | None = None,
    first_frame_path: str | None = None,
) -> VideoProject:
    now = datetime(2026, 12, 26, 0, 0, tzinfo=UTC)
    steps: list[VideoProjectStep] = []
    current_index = 0
    if first_frame_path is not None:
        steps.append(
            VideoProjectStep(
                key=StepKey.KEYFRAME_IMAGES,
                label="Generate keyframes",
                gate_after=None,
                status=VideoStepStatus.COMPLETED,
                output={
                    "data": {
                        "images": [
                            {
                                "storage_path": first_frame_path,
                                "mime_type": "image/png",
                            }
                        ]
                    }
                },
            )
        )
        current_index = 1
    steps.append(
        VideoProjectStep(
            key=StepKey.SEEDANCE_CLIPS,
            label="Generate video clip",
            gate_after=None,
            status=VideoStepStatus.RUNNING,
        )
    )
    return VideoProject(
        id=project_id or uuid4(),
        scene=SceneKey.S3_INFLUENCER_REMIX,
        title="JIT test project",
        brief=brief,
        status=VideoProjectStatus.RUNNING,
        steps=tuple(steps),
        current_step_index=current_index,
        revision=1,
        created_at=now,
        updated_at=now,
    )


def _make_executor(
    store: DualWriteObjectStore,
    tmp_path: Path,
    *,
    tenant_id: UUID = TENANT_A,
    ttl_seconds: int = 900,
) -> VideoProjectStepExecutor:
    return VideoProjectStepExecutor(
        text_provider=None,  # type: ignore[arg-type]
        video_provider=None,  # type: ignore[arg-type]
        intake=None,  # type: ignore[arg-type]
        probe=None,  # type: ignore[arg-type]
        assembler=None,  # type: ignore[arg-type]
        journal=None,  # type: ignore[arg-type]
        output_root=tmp_path,
        object_store=store,
        ssrf_guard=SsrfGuard(_PublicResolver()),
        tenant_id=tenant_id,
        motion_reference_presign_ttl_seconds=ttl_seconds,
    )


async def test_legacy_prefix_read_only_fallback_and_new_write_uses_neutral_prefix(
    tmp_path: Path,
) -> None:
    objects: dict[str, bytes] = {
        f"/sv-agent/prod/media/tenants/{TENANT_A}/motion-references/old.mp4": b"legacy-a",
        f"/sv-agent/prod/media/tenants/{TENANT_B}/motion-references/secret.mp4": b"legacy-b",
    }
    requested: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append((request.method, request.url.path))
        if request.method == "PUT":
            objects[request.url.path] = request.content
            return httpx.Response(200)
        data = objects.get(request.url.path)
        if data is None:
            return httpx.Response(404)
        return httpx.Response(200, content=data)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        cos = CosHttpObjectStore(
            bucket="demo-1250000000",
            region="ap-singapore",
            secret_id="AKIDtest",
            secret_key="secret-key",
            prefix="product-video-workbench/media",
            legacy_read_prefixes=("sv-agent/prod/media",),
            client=client,
        )
        # New write goes strictly to the neutral prefix.
        written = await cos.put_bytes(
            f"tenants/{TENANT_A}/motion-references/new.mp4",
            b"new-a",
            content_type="video/mp4",
        )
        assert written.key == f"product-video-workbench/media/tenants/{TENANT_A}/motion-references/new.mp4"

        # Old object under legacy prefix stays readable via 404 fallback without rewriting.
        dest = tmp_path / "old.mp4"
        fetched = await cos.get_to_file(
            f"tenants/{TENANT_A}/motion-references/old.mp4",
            dest,
        )
        assert fetched is not None
        assert fetched.key == f"sv-agent/prod/media/tenants/{TENANT_A}/motion-references/old.mp4"
        assert dest.read_bytes() == b"legacy-a"
        assert ("PUT", f"/product-video-workbench/media/tenants/{TENANT_A}/motion-references/old.mp4") not in requested

        # Tenant A cannot read Tenant B's legacy object through path validation guard.
        from app.adapters.storage.tenant_paths import parse_tenant_motion_reference_key

        parsed_b = parse_tenant_motion_reference_key(
            f"tenants/{TENANT_B}/motion-references/secret.mp4"
        )
        assert parsed_b is not None and parsed_b[0] != TENANT_A


async def test_jit_presign_ttl_capped_at_900_and_digest_is_stable_across_retries(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _cos_store(tmp_path)
    executor = _make_executor(store, tmp_path, tenant_id=TENANT_A, ttl_seconds=3600)
    object_key = f"tenants/{TENANT_A}/motion-references/{'a' * 64}.mp4"
    project = _make_s3_project({"motion_reference_object_key": object_key})

    monkeypatch.setattr(time, "time", lambda: 1_700_000_000)
    url_1, digest_1 = await executor._resolve_motion_reference(project)
    monkeypatch.setattr(time, "time", lambda: 1_700_000_120)
    url_2, digest_2 = await executor._resolve_motion_reference(project)

    assert url_1 is not None and url_2 is not None
    assert url_1 != url_2
    assert digest_1 == digest_2 == f"object_key:{object_key}"

    for signed in (url_1, url_2):
        qs = parse_qs(urlparse(signed).query)
        start_s, end_s = (int(p) for p in qs["q-sign-time"][0].split(";"))
        assert end_s - start_s == 960  # (now - 60) .. (now + 900)


async def test_legacy_24h_cos_url_converts_to_jit_and_blocks_cross_tenant(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _cos_store(tmp_path)
    executor = _make_executor(store, tmp_path, tenant_id=TENANT_A)
    monkeypatch.setattr(time, "time", lambda: 1_700_000_500)

    # Own-tenant legacy 24h COS URL -> converted to JIT <= 900s + stable object_key anchor.
    rel_a = f"tenants/{TENANT_A}/motion-references/{'b' * 64}.mp4"
    legacy_url_a = (
        f"https://demo-1250000000.cos.ap-singapore.myqcloud.com/"
        f"sv-agent/prod/media/{rel_a}?q-sign-time=1;999999&q-signature=old"
    )
    url, digest = await executor._resolve_motion_reference(
        _make_s3_project({"motion_video_url": legacy_url_a})
    )
    assert url is not None
    assert "q-signature=old" not in url
    assert digest == f"object_key:{rel_a}"
    qs = parse_qs(urlparse(url).query)
    start_s, end_s = (int(p) for p in qs["q-sign-time"][0].split(";"))
    assert end_s - start_s == 960

    # Cross-tenant legacy COS URL -> fail closed!
    rel_b = f"tenants/{TENANT_B}/motion-references/{'c' * 64}.mp4"
    legacy_url_b = (
        f"https://demo-1250000000.cos.ap-singapore.myqcloud.com/"
        f"sv-agent/prod/media/{rel_b}?q-signature=old"
    )
    with pytest.raises(StepBlocked) as exc_info:
        await executor._resolve_motion_reference(
            _make_s3_project({"motion_video_url": legacy_url_b})
        )
    assert exc_info.value.code == "MOTION_REFERENCE_INVALID"

    # External non-COS public HTTPS URL -> kept via SsrfGuard.
    ext_url = "https://cdn.example.com/public-motion.mp4"
    resolved_ext, ext_digest = await executor._resolve_motion_reference(
        _make_s3_project({"motion_video_url": ext_url})
    )
    assert resolved_ext == ext_url
    assert ext_digest == ext_url


async def test_video_retry_changes_jit_url_keeps_idempotency_key_and_avoids_double_submit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Constraint #3 (M1-3 semantics): retrying _video at a later timestamp produces a
    new short-lived signed URL (TTL <= 900s), identical input_digest & idempotency_key,
    and resumes the existing provider task without submitting a second paid call."""

    class _StubJournal:
        def __init__(self) -> None:
            self.reservations: list[dict[str, Any]] = []
            self.submissions: dict[tuple[UUID, str], VideoSubmission] = {}
            self.accepted: list[str] = []
            self.completed: list[dict[str, Any]] = []

        async def reserve_video_submit(
            self,
            project_id: UUID,
            step_key: str,
            *,
            input_digest: str,
            idempotency_key: str,
            provider: str,
            model: str,
            duration_seconds: float,
            limits: Any,
            lease_token: UUID | None = None,
        ) -> VideoSubmitReservation:
            self.reservations.append(
                {
                    "project_id": project_id,
                    "step_key": step_key,
                    "input_digest": input_digest,
                    "idempotency_key": idempotency_key,
                }
            )
            existing = self.submissions.get((project_id, step_key))
            if existing is not None:
                return VideoSubmitReservation(kind="resume", submission=existing)
            return VideoSubmitReservation(kind="proceed", attempt_id=uuid4())

        async def mark_submit_accepted(
            self, attempt_id: UUID, *, external_task_id: str
        ) -> None:
            self.accepted.append(external_task_id)

        async def record_submitted(
            self, project_id: UUID, step_key: str, submission: VideoSubmission
        ) -> None:
            self.submissions[(project_id, step_key)] = submission

        async def record_provider_completed(
            self, project_id: UUID, step_key: str, payload: dict[str, Any]
        ) -> None:
            self.completed.append(payload)

    class _StubVideoProvider:
        provider_label = "stub-video"

        def __init__(self) -> None:
            self.requests: list[VideoGenerationRequest] = []

        async def submit(self, request: VideoGenerationRequest) -> VideoSubmission:
            self.requests.append(request)
            return VideoSubmission(
                provider=self.provider_label,
                model=request.model,
                task_id="task-once-123",
                state=VideoTaskState.QUEUED,
            )

        async def get_status(self, submission: VideoSubmission) -> VideoTaskStatus:
            return VideoTaskStatus(
                task_id=submission.task_id,
                state=VideoTaskState.SUCCEEDED,
                output_url="https://cdn.example.com/generated-clip.mp4",
            )

    class _StubIntake:
        async def download(self, url: str, target_dir: Path) -> DownloadedMedia:
            target_dir.mkdir(parents=True, exist_ok=True)
            out = target_dir / "downloaded.mp4"
            out.write_bytes(b"fake-mp4-output")
            return DownloadedMedia(
                path=out,
                mime_type="video/mp4",
                size_bytes=len(b"fake-mp4-output"),
                sha256="a" * 64,
            )

    class _StubProbe:
        async def probe(self, media: DownloadedMedia) -> MediaProbeResult:
            return MediaProbeResult(
                duration_seconds=5.0,
                width=720,
                height=1280,
                video_codec="h264",
                has_audio=False,
            )

    store = _cos_store(tmp_path)
    journal = _StubJournal()
    provider = _StubVideoProvider()
    executor = VideoProjectStepExecutor(
        text_provider=None,  # type: ignore[arg-type]
        video_provider=provider,
        intake=_StubIntake(),
        probe=_StubProbe(),
        assembler=None,  # type: ignore[arg-type]
        journal=journal,  # type: ignore[arg-type]
        output_root=tmp_path,
        object_store=store,
        ssrf_guard=SsrfGuard(_PublicResolver()),
        tenant_id=TENANT_A,
        motion_reference_presign_ttl_seconds=900,
    )

    project_id = uuid4()
    frame_rel = f"tenants/{TENANT_A}/{project_id}/images/first.png"
    frame_file = tmp_path / frame_rel
    frame_file.parent.mkdir(parents=True, exist_ok=True)
    frame_file.write_bytes(b"\x89PNG\r\n\x1a\nfake")

    object_key = f"tenants/{TENANT_A}/motion-references/{'e' * 64}.mp4"
    project = _make_s3_project(
        {
            "motion_reference_object_key": object_key,
            "prompt": "Smooth turntable product shot",
        },
        project_id=project_id,
        first_frame_path=frame_rel,
    )
    step = project.steps[-1]

    captured_urls: list[str] = []
    orig_resolve = executor._resolve_motion_reference

    async def _spy_resolve(proj: VideoProject) -> tuple[str | None, str | None]:
        signed, anchor = await orig_resolve(proj)
        if signed is not None:
            captured_urls.append(signed)
        return signed, anchor

    monkeypatch.setattr(executor, "_resolve_motion_reference", _spy_resolve)

    # Attempt 1 at t0 submits once.
    monkeypatch.setattr(time, "time", lambda: 1_700_001_000)
    await executor._video(project, step)

    # Attempt 2 at t0 + 300s generates a DIFFERENT JIT URL (TTL <= 900s),
    # computes the IDENTICAL input_digest and idempotency_key, and resumes
    # without calling provider.submit a second time.
    monkeypatch.setattr(time, "time", lambda: 1_700_001_300)
    await executor._video(project, step)

    assert len(captured_urls) == 2
    assert captured_urls[0] != captured_urls[1]
    for signed in captured_urls:
        qs = parse_qs(urlparse(signed).query)
        start_s, end_s = (int(p) for p in qs["q-sign-time"][0].split(";"))
        assert end_s - start_s == 960  # (now - 60) .. (now + 900)

    assert len(journal.reservations) == 2
    assert journal.reservations[0]["input_digest"] == journal.reservations[1]["input_digest"]
    assert (
        journal.reservations[0]["idempotency_key"]
        == journal.reservations[1]["idempotency_key"]
    )
    assert len(provider.requests) == 1
    assert journal.accepted == ["task-once-123"]
