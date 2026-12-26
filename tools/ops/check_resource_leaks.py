"""Repeatable resource leak detector for TECH-020 / M3-4.

Exercises normal and exception-injected paths of:
- Review bundle export (`VideoProjectReviewService.bundle`)
- Remote object download without a shared client (`CosHttpObjectStore.get_to_file`)
- Optional SQLAlchemy engine session checkout/return (when `--database-url` is provided)

Measures deltas across iterations for:
- Open file descriptors (`/dev/fd` on macOS, `/proc/self/fd` on Linux)
- Unclosed `httpx.AsyncClient` instances tracked during the run
- Residual files inside the isolated temp directory
- SQLAlchemy pool checked-out connections (when `--database-url` is provided)

Exits 0 when all deltas stay within configured thresholds, non-zero otherwise.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import sys
import tempfile
import time
import zipfile
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch
from uuid import uuid4

import httpx

_REPO_ROOT = Path(__file__).resolve().parents[2]
_API_ROOT = _REPO_ROOT / "apps" / "api"
if str(_API_ROOT) not in sys.path:
    sys.path.insert(0, str(_API_ROOT))

from app.adapters.db.tenant_guard import tenant_scope
from app.adapters.storage.object_store import CosHttpObjectStore
from app.application.video_project_reviews import VideoProjectReviewService
from app.domain.video.projects import (
    FactBindingMode,
    VideoProject,
    VideoProjectStep,
    VideoStepStatus,
)
from app.domain.video.review import ReviewThresholds
from app.domain.video.scenes import SceneKey, StepKey
from app.ports.object_store import ObjectStoreError


def _count_open_fds() -> int:
    for fd_dir in ("/proc/self/fd", "/dev/fd"):
        if os.path.isdir(fd_dir):
            return len(os.listdir(fd_dir))
    return -1


def _count_temp_entries(root: Path) -> int:
    if not root.exists():
        return 0
    return sum(1 for _ in root.rglob("*"))


class _DummyContactSheet:
    async def create(self, _video_path: Path, output_path: Path) -> Path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"\xff\xd8\xff\xe0dummy-jpeg")
        return output_path


class _SyntheticReviewRepo:
    def __init__(self, project: VideoProject) -> None:
        self._project = project

    async def get(self, project_id: Any) -> VideoProject | None:
        return self._project if project_id == self._project.id else None

    async def get_for_update(self, project_id: Any) -> VideoProject | None:
        return await self.get(project_id)

    async def list_provider_events(self, _project_id: Any) -> list[Any]:
        return []

    async def list_events(self, _project_id: Any, **_kwargs: Any) -> list[Any]:
        return []


def _make_synthetic_project(
    project_id: Any,
    rel_video: str,
    sha256: str,
) -> VideoProject:
    base = VideoProject.create(
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="Leak check project",
        brief={
            "product_name": "Bottle Warmer",
            "selling_points": ["fast heating"],
            "usage_scene": "night feed",
            "tone": "neutral",
            "duration_seconds": 5,
        },
        fact_binding_mode=FactBindingMode.LEGACY_UNBOUND,
    )
    steps: list[VideoProjectStep] = []
    for step in base.steps:
        if step.key is StepKey.ASSEMBLE_FINAL:
            steps.append(
                replace(
                    step,
                    status=VideoStepStatus.COMPLETED,
                    output={
                        "step": "assemble_final",
                        "data": {
                            "storage_path": rel_video,
                            "sha256": sha256,
                            "duration_seconds": 5.0,
                            "quality": {"passed": True, "silence_ratio": 0.0},
                        },
                    },
                )
            )
        else:
            steps.append(step)
    return VideoProject(
        id=project_id,
        scene=base.scene,
        title=base.title,
        brief=base.brief,
        status=base.status,
        steps=tuple(steps),
        current_step_index=base.current_step_index,
        revision=base.revision,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
        fact_binding_mode=FactBindingMode.LEGACY_UNBOUND,
    )


class _TrackedAsyncClient(httpx.AsyncClient):
    created = 0
    closed = 0
    transport_override: httpx.AsyncBaseTransport | None = None

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        if self.transport_override is not None and "transport" not in kwargs:
            kwargs["transport"] = self.transport_override
        self._counted_close = False
        type(self).created += 1
        super().__init__(*args, **kwargs)

    def _record_closed(self) -> None:
        if not self._counted_close and self.is_closed:
            self._counted_close = True
            type(self).closed += 1

    async def aclose(self) -> None:
        await super().aclose()
        self._record_closed()

    async def __aexit__(self, *args: object) -> None:
        await super().__aexit__(*args)
        self._record_closed()


@dataclass(frozen=True, slots=True)
class LeakReport:
    iterations: int
    elapsed_seconds: float
    fd_start: int
    fd_end: int
    fd_delta: int
    http_clients_created: int
    http_clients_closed: int
    http_clients_unclosed: int
    temp_entries_start: int
    temp_entries_end: int
    temp_entries_delta: int
    db_checked_out_delta: int
    ok: bool


async def run_leak_check(
    *,
    iterations: int = 30,
    duration_seconds: float | None = None,
    max_fd_delta: int = 5,
    max_temp_delta: int = 0,
    database_url: str | None = None,
) -> LeakReport:
    started_at = time.monotonic()
    tenant_id = uuid4()

    with tempfile.TemporaryDirectory(prefix="rem-leak-check-") as work_dir_str:
        work_dir = Path(work_dir_str)
        output_root = work_dir / "outputs"
        scratch_tmp = work_dir / "tmp"
        scratch_tmp.mkdir(parents=True, exist_ok=True)
        download_dir = work_dir / "downloads"
        download_dir.mkdir(parents=True, exist_ok=True)

        video_bytes = b"\x00\x00\x00\x18ftypmp42synthetic-video"
        sha256 = hashlib.sha256(video_bytes).hexdigest()
        project_id = uuid4()
        rel_video = f"tenants/{tenant_id}/{project_id}/final.mp4"
        project = _make_synthetic_project(project_id, rel_video, sha256)
        video_path = output_root / rel_video
        video_path.parent.mkdir(parents=True, exist_ok=True)
        video_path.write_bytes(video_bytes)

        stub_session = type("_StubSession", (), {"info": {"tenant_id": tenant_id}})()
        service = VideoProjectReviewService(
            session=stub_session,  # type: ignore[arg-type]
            output_root=output_root,
            thresholds=ReviewThresholds(
                max_duration_deviation_seconds=2.0,
                warn_silence_ratio=0.5,
            ),
            contact_sheet=_DummyContactSheet(),
        )
        service._repository = _SyntheticReviewRepo(project)  # type: ignore[assignment]

        # Stub session tenant resolution for synthetic repo mode.
        async def _fake_get_with_scope(_project_id: Any) -> VideoProject | None:
            return project

        def _cos_handler(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            if path.endswith("/ok.bin"):
                return httpx.Response(200, content=b"synthetic-remote-bytes")
            if path.endswith("/missing.bin"):
                return httpx.Response(404)
            if path.endswith("/error.bin"):
                return httpx.Response(500, text="upstream boom")
            return httpx.Response(404)

        _TrackedAsyncClient.created = 0
        _TrackedAsyncClient.closed = 0
        _TrackedAsyncClient.transport_override = httpx.MockTransport(_cos_handler)

        cos_store = CosHttpObjectStore(
            bucket="synthetic-bucket",
            region="ap-singapore",
            secret_id="AKIDsynthetic",
            secret_key="synthetic-secret",
            prefix="product-video-workbench/media",
            client=None,
        )

        engine = None
        if database_url:
            from sqlalchemy import text
            from sqlalchemy.ext.asyncio import create_async_engine

            engine = create_async_engine(database_url, pool_size=2, max_overflow=2)
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))

        # Warm up once before measuring baseline FDs and pool state.
        old_tempdir = tempfile.tempdir
        tempfile.tempdir = str(scratch_tmp)
        try:
            with (
                tenant_scope(tenant_id),
                patch("app.adapters.storage.object_store.httpx.AsyncClient", _TrackedAsyncClient),
                patch(
                    "app.application.video_project_reviews.resolve_session_tenant",
                    return_value=tenant_id,
                ),
            ):
                warm_zip = await service.bundle(project.id)
                warm_zip.unlink(missing_ok=True)
                await cos_store.get_to_file("ok.bin", download_dir / "warm.bin")
                (download_dir / "warm.bin").unlink(missing_ok=True)

                fd_start = _count_open_fds()
                temp_start = _count_temp_entries(scratch_tmp)
                pool_start = (
                    engine.pool.checkedout() if engine is not None and hasattr(engine.pool, "checkedout") else 0
                )

                completed = 0
                deadline = started_at + duration_seconds if duration_seconds else None
                real_zip_write = zipfile.ZipFile.write

                while True:
                    if deadline is not None:
                        if time.monotonic() >= deadline:
                            break
                    elif completed >= iterations:
                        break

                    # 1. Normal bundle export (caller deletes after sending)
                    zip_path = await service.bundle(project.id)
                    zip_path.unlink(missing_ok=True)

                    # 2. Exception-injected bundle export (must self-clean temp zip)
                    def _boom_write(self_zf: zipfile.ZipFile, filename: Any, *args: Any, **kwargs: Any) -> Any:
                        if str(args[0] if args else "") == "contact-sheet.jpg":
                            raise RuntimeError("injected zip failure")
                        return real_zip_write(self_zf, filename, *args, **kwargs)

                    with patch.object(zipfile.ZipFile, "write", _boom_write):
                        try:
                            await service.bundle(project.id)
                        except RuntimeError:
                            pass

                    # 3. COS get_to_file without shared client: 200 / 404 / 500
                    dest = download_dir / f"obj-{completed % 4}.bin"
                    await cos_store.get_to_file("ok.bin", dest)
                    dest.unlink(missing_ok=True)
                    await cos_store.get_to_file("missing.bin", dest)
                    try:
                        await cos_store.get_to_file("error.bin", dest)
                    except ObjectStoreError:
                        pass

                    # 4. Optional DB checkout / return
                    if engine is not None:
                        from sqlalchemy import text

                        async with engine.connect() as conn:
                            await conn.execute(text("SELECT 1"))

                    completed += 1

                fd_end = _count_open_fds()
                temp_end = _count_temp_entries(scratch_tmp)
                pool_end = (
                    engine.pool.checkedout() if engine is not None and hasattr(engine.pool, "checkedout") else 0
                )
        finally:
            tempfile.tempdir = old_tempdir
            _TrackedAsyncClient.transport_override = None
            if engine is not None:
                await engine.dispose()

        fd_delta = 0 if (fd_start < 0 or fd_end < 0) else (fd_end - fd_start)
        temp_delta = temp_end - temp_start
        unclosed = _TrackedAsyncClient.created - _TrackedAsyncClient.closed
        pool_delta = pool_end - pool_start
        ok = (
            fd_delta <= max_fd_delta
            and temp_delta <= max_temp_delta
            and unclosed == 0
            and pool_delta == 0
        )
        return LeakReport(
            iterations=completed,
            elapsed_seconds=round(time.monotonic() - started_at, 3),
            fd_start=fd_start,
            fd_end=fd_end,
            fd_delta=fd_delta,
            http_clients_created=_TrackedAsyncClient.created,
            http_clients_closed=_TrackedAsyncClient.closed,
            http_clients_unclosed=unclosed,
            temp_entries_start=temp_start,
            temp_entries_end=temp_end,
            temp_entries_delta=temp_delta,
            db_checked_out_delta=pool_delta,
            ok=ok,
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Run TECH-020 resource leak detection loop.")
    parser.add_argument("--iterations", type=int, default=30, help="Number of loop iterations.")
    parser.add_argument(
        "--duration-seconds",
        type=float,
        default=None,
        help="Optional duration override (e.g. 86400 for 24h soak run).",
    )
    parser.add_argument("--max-fd-delta", type=int, default=5, help="Allowed open FD increase.")
    parser.add_argument("--max-temp-delta", type=int, default=0, help="Allowed residual temp files.")
    parser.add_argument(
        "--database-url",
        type=str,
        default=os.environ.get("TEST_DATABASE_URL"),
        help="Optional PostgreSQL async URL to also monitor SQLAlchemy pool checkouts.",
    )
    args = parser.parse_args()
    report = asyncio.run(
        run_leak_check(
            iterations=args.iterations,
            duration_seconds=args.duration_seconds,
            max_fd_delta=args.max_fd_delta,
            max_temp_delta=args.max_temp_delta,
            database_url=args.database_url,
        )
    )
    print(json.dumps(asdict(report), indent=2))
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
