"""W5-FIX5 (FU-W5-04) deterministic barrier & lock_timeout regression tests for shot lock order.

Global ascending lock order:
    tenant_points_accounts -> video_projects -> video_project_shots -> video_project_shot_versions

Covers:
1. cancel_shot vs VideoShotExecutor Tx 1 (pending -> generating) barrier deadlock test.
2. cancel_shot vs VideoShotExecutor Tx 2 (succeeded finalization) barrier deadlock test.
3. Direct lock_timeout proof that executor Tx 3 (failed), Tx 4 (_mark_version_cancelled),
   and Tx 5 (_revert_version_to_pending) acquire video_project_shots FOR UPDATE BEFORE
   video_project_shot_versions FOR UPDATE.
4. dead_letter_shot_version (outbox.py) lock-order proof against concurrent shot lock holder
   and cancel_shot, plus cancel_project (video_shots.py) lock order proof.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.adapters.db.tenant_guard import bind_session_tenant, tenant_scope
from app.adapters.db.video_shot_repository import VideoShotRepository
from app.application.outbox import dead_letter_shot_version
from app.application.video_project_journal import DbVideoProjectStepJournal
from app.application.video_shot_executor import VideoShotExecutor
from app.application.video_shots import StoryboardProjectCreateCommand, VideoShotService
from app.domain.video.budget import BudgetLimits
from app.domain.video.shots import ShotStatus
from app.ports.video_provider import VideoProviderError
from tests.integration.video.test_multishot_pipeline_integration import (
    _db_url,
    _FakeAssembler,
    _FakeIntake,
    _FakeProbe,
    _FakeTtsProvider,
    _FakeVideoProvider,
    _seed_storyboard,
    _seed_tenant_with_credits,
)


def _conc_url() -> str:
    return os.environ.get("SV_CONCURRENCY_TEST_DATABASE_URL") or _db_url()


class _FailingVideoProvider(_FakeVideoProvider):
    async def submit(self, request: Any) -> Any:
        raise VideoProviderError("Simulated provider rejection", submit_outcome="not_accepted")


def _make_executor(
    factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    tid: UUID,
    *,
    video_provider: _FakeVideoProvider | None = None,
) -> VideoShotExecutor:
    return VideoShotExecutor(
        session_factory=factory,
        video_provider=video_provider or _FakeVideoProvider(),
        tts_provider=_FakeTtsProvider(),
        intake=_FakeIntake(),
        probe=_FakeProbe(),
        assembler=_FakeAssembler(),
        journal=DbVideoProjectStepJournal(factory, tenant_id=tid),
        output_root=tmp_path,
        budget_limits=BudgetLimits.for_multi_shot(target_duration_seconds=15),
        tenant_id=tid,
        poll_interval_seconds=0.01,
        requeue_on_poll_pending=False,
    )


async def _seed_single_pending_shot(
    factory: async_sessionmaker[AsyncSession],
) -> tuple[UUID, UUID, UUID, UUID]:
    async with factory() as s, s.begin():
        tid = await _seed_tenant_with_credits(s, credits=50_000)
        sb_id, _src, _snap, _fact, _pf = await _seed_storyboard(
            s, tid, shot_count=5, shot_duration=3
        )
        svc = VideoShotService(s, tenant_id=tid)
        proj, shots = await svc.create_project_from_storyboard(
            StoryboardProjectCreateCommand(
                storyboard_id=sb_id,
                title="W5-FIX5 lock order regression",
                brief={
                    "voice_id": "voice-uniform-1",
                    "tts_speed": 1.0,
                    "aspect_ratio": "9:16",
                    "selling_points": ["12 hours insulation"],
                    "usage_scene": "commute",
                    "tone": "warm",
                },
                target_duration_seconds=15,
                skip_script_gate=True,
            )
        )
        dispatched = await svc.dispatch_shot_generation(proj.id, shots[0].id)
        return tid, proj.id, dispatched.shot.id, dispatched.version.id


async def test_w5_fix5_cancel_shot_vs_executor_pending_to_generating_does_not_deadlock(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """cancel_shot vs executor Tx 1 (pending -> generating) must share lock order and never resurrect cancelled shot."""

    async def _allow_paid(_op: str) -> None:
        return None

    monkeypatch.setattr("app.application.video_shot_executor.ensure_paid_calls_enabled", _allow_paid)
    engine = create_async_engine(_conc_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        tid, proj_id, shot_id, ver_id = await _seed_single_pending_shot(factory)
        executor = _make_executor(factory, tmp_path, tid)

        cancel_locked_shot = asyncio.Event()
        executor_locked_version = asyncio.Event()
        orig_get_shot = VideoShotRepository.get_shot
        orig_update_shot_version = VideoShotRepository.update_shot_version

        async def _wrapped_get_shot(self: VideoShotRepository, *args: Any, **kwargs: Any) -> Any:
            result = await orig_get_shot(self, *args, **kwargs)
            task = asyncio.current_task()
            if (
                task is not None
                and task.get_name() == "w5fix5-cancel"
                and kwargs.get("for_update")
                and len(args) >= 2
                and args[1] == shot_id
            ):
                cancel_locked_shot.set()
                try:
                    await asyncio.wait_for(executor_locked_version.wait(), timeout=0.5)
                except TimeoutError:
                    pass
            return result

        async def _wrapped_update_shot_version(
            self: VideoShotRepository, version_id: UUID, *args: Any, **kwargs: Any
        ) -> Any:
            result = await orig_update_shot_version(self, version_id, *args, **kwargs)
            task = asyncio.current_task()
            if (
                task is not None
                and task.get_name() == "w5fix5-executor"
                and version_id == ver_id
                and kwargs.get("values", {}).get("status") == ShotStatus.GENERATING.value
            ):
                executor_locked_version.set()
                await asyncio.wait_for(cancel_locked_shot.wait(), timeout=5.0)
            return result

        monkeypatch.setattr(VideoShotRepository, "get_shot", _wrapped_get_shot)
        monkeypatch.setattr(VideoShotRepository, "update_shot_version", _wrapped_update_shot_version)

        async def _run_cancel() -> None:
            async with factory() as s, s.begin():
                bind_session_tenant(s, tid)
                await VideoShotService(s, tenant_id=tid).cancel_shot(proj_id, shot_id)

        async def _run_executor() -> None:
            with tenant_scope(tid):
                await executor.execute_shot_version(proj_id, ver_id, tenant_id=tid)

        t_cancel = asyncio.create_task(_run_cancel(), name="w5fix5-cancel")
        t_exec = asyncio.create_task(_run_executor(), name="w5fix5-executor")
        await asyncio.gather(t_cancel, t_exec)

        async with factory() as s:
            bind_session_tenant(s, tid)
            repo = VideoShotRepository(s, tenant_id=tid)
            final_shot = await repo.get_shot(proj_id, shot_id, include_archived=True)
            final_ver = await repo.get_shot_version(ver_id)
            assert final_shot is not None and final_ver is not None
            assert final_shot.status == final_ver.status
            assert final_ver.status in (ShotStatus.CANCELLED, ShotStatus.SUCCEEDED)
    finally:
        await engine.dispose()


async def test_w5_fix5_cancel_shot_vs_executor_finalize_succeeded_does_not_deadlock(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """cancel_shot vs executor Tx 2 (succeeded finalization) must not deadlock."""

    async def _allow_paid(_op: str) -> None:
        return None

    monkeypatch.setattr("app.application.video_shot_executor.ensure_paid_calls_enabled", _allow_paid)
    engine = create_async_engine(_conc_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        tid, proj_id, shot_id, ver_id = await _seed_single_pending_shot(factory)
        rel_clip = f"preexisting/{ver_id}/clip.mp4"
        clip_file = tmp_path / rel_clip
        clip_file.parent.mkdir(parents=True, exist_ok=True)
        clip_bytes = b"fake-mp4-bytes"
        clip_file.write_bytes(clip_bytes)
        clip_sha = hashlib.sha256(clip_bytes).hexdigest()
        rel_tts = f"preexisting/{ver_id}/tts.mp3"
        tts_file = tmp_path / rel_tts
        tts_bytes = b"fake-mp3-bytes"
        tts_file.write_bytes(tts_bytes)
        tts_sha = hashlib.sha256(tts_bytes).hexdigest()

        async with factory() as s, s.begin():
            bind_session_tenant(s, tid)
            await VideoShotRepository(s, tenant_id=tid).update_shot_version(
                ver_id,
                values={
                    "clip_storage_path": rel_clip,
                    "clip_sha256": clip_sha,
                    "clip_duration_seconds": 3.0,
                    "requested_provider_duration_seconds": 3,
                    "tts_storage_path": rel_tts,
                    "tts_sha256": tts_sha,
                    "tts_duration_seconds": 3.0,
                },
            )

        executor = _make_executor(factory, tmp_path, tid)
        cancel_locked_shot = asyncio.Event()
        executor_locked_version = asyncio.Event()
        orig_get_shot = VideoShotRepository.get_shot
        orig_update_shot_version = VideoShotRepository.update_shot_version

        async def _wrapped_get_shot(self: VideoShotRepository, *args: Any, **kwargs: Any) -> Any:
            result = await orig_get_shot(self, *args, **kwargs)
            task = asyncio.current_task()
            if (
                task is not None
                and task.get_name() == "w5fix5-cancel-succ"
                and kwargs.get("for_update")
                and len(args) >= 2
                and args[1] == shot_id
            ):
                cancel_locked_shot.set()
                try:
                    await asyncio.wait_for(executor_locked_version.wait(), timeout=0.5)
                except TimeoutError:
                    pass
            return result

        async def _wrapped_update_shot_version(
            self: VideoShotRepository, version_id: UUID, *args: Any, **kwargs: Any
        ) -> Any:
            result = await orig_update_shot_version(self, version_id, *args, **kwargs)
            task = asyncio.current_task()
            if (
                task is not None
                and task.get_name() == "w5fix5-exec-succ"
                and version_id == ver_id
                and kwargs.get("values", {}).get("status") == ShotStatus.SUCCEEDED.value
            ):
                executor_locked_version.set()
                await asyncio.wait_for(cancel_locked_shot.wait(), timeout=5.0)
            return result

        monkeypatch.setattr(VideoShotRepository, "get_shot", _wrapped_get_shot)
        monkeypatch.setattr(VideoShotRepository, "update_shot_version", _wrapped_update_shot_version)

        async def _run_cancel() -> None:
            async with factory() as s, s.begin():
                bind_session_tenant(s, tid)
                await VideoShotService(s, tenant_id=tid).cancel_shot(proj_id, shot_id)

        async def _run_executor() -> None:
            with tenant_scope(tid):
                await executor.execute_shot_version(proj_id, ver_id, tenant_id=tid)

        t_cancel = asyncio.create_task(_run_cancel(), name="w5fix5-cancel-succ")
        t_exec = asyncio.create_task(_run_executor(), name="w5fix5-exec-succ")
        await asyncio.gather(t_cancel, t_exec)

        async with factory() as s:
            bind_session_tenant(s, tid)
            repo = VideoShotRepository(s, tenant_id=tid)
            final_shot = await repo.get_shot(proj_id, shot_id, include_archived=True)
            final_ver = await repo.get_shot_version(ver_id)
            assert final_shot is not None and final_ver is not None
            assert final_shot.status == final_ver.status
            assert final_ver.status in (ShotStatus.CANCELLED, ShotStatus.SUCCEEDED)
    finally:
        await engine.dispose()


@pytest.mark.parametrize("mode", ["failed", "cancelled", "revert_pending"])
async def test_w5_fix5_executor_finalize_paths_lock_shot_before_version(
    mode: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """While Tx A holds video_project_shots lock, executor finalize paths must NOT lock version first."""

    async def _allow_paid(_op: str) -> None:
        return None

    monkeypatch.setattr("app.application.video_shot_executor.ensure_paid_calls_enabled", _allow_paid)
    engine = create_async_engine(_conc_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        tid, proj_id, shot_id, ver_id = await _seed_single_pending_shot(factory)
        async with factory() as s:
            bind_session_tenant(s, tid)
            ver = await VideoShotRepository(s, tenant_id=tid).get_shot_version(ver_id)
            assert ver is not None

        executor = _make_executor(
            factory,
            tmp_path,
            tid,
            video_provider=_FailingVideoProvider() if mode == "failed" else None,
        )
        if mode == "failed":
            # Ensure executor bypasses Tx 1 (already generating) so it goes straight to provider error -> Tx 3.
            async with factory() as s, s.begin():
                bind_session_tenant(s, tid)
                await VideoShotRepository(s, tenant_id=tid).update_shot_version(
                    ver_id, values={"status": ShotStatus.GENERATING.value}
                )
                await VideoShotRepository(s, tenant_id=tid).update_shot(
                    proj_id, shot_id, values={"status": ShotStatus.GENERATING.value}
                )

        tx_a_holding_shot = asyncio.Event()
        tx_b_in_finalize = asyncio.Event()
        tx_a_done = asyncio.Event()

        if mode == "failed":
            from app.application import video_shot_executor as _vse_mod

            orig_close = _vse_mod.close_open_shot_version_attempts

            async def _wrapped_close(*args: Any, **kwargs: Any) -> Any:
                res = await orig_close(*args, **kwargs)
                tx_b_in_finalize.set()
                await asyncio.wait_for(tx_a_holding_shot.wait(), timeout=5.0)
                return res

            monkeypatch.setattr(_vse_mod, "close_open_shot_version_attempts", _wrapped_close)

        async def _tx_a_hold_shot_then_probe_version() -> None:
            try:
                if mode == "failed":
                    await asyncio.wait_for(tx_b_in_finalize.wait(), timeout=5.0)
                async with factory() as s, s.begin():
                    bind_session_tenant(s, tid)
                    await s.execute(text("SET LOCAL lock_timeout = '400ms'"))
                    repo = VideoShotRepository(s, tenant_id=tid)
                    assert await repo.get_shot(proj_id, shot_id, for_update=True) is not None
                    tx_a_holding_shot.set()
                    await asyncio.sleep(0.25)
                    # If Tx B locked version BEFORE shot, this raises LockNotAvailableError (or deadlock).
                    assert await repo.get_shot_version(ver_id, for_update=True) is not None
            finally:
                tx_a_done.set()

        async def _tx_b_executor_path() -> None:
            if mode != "failed":
                await asyncio.wait_for(tx_a_holding_shot.wait(), timeout=5.0)
            with tenant_scope(tid):
                if mode == "failed":
                    await executor.execute_shot_version(proj_id, ver_id, tenant_id=tid)
                elif mode == "cancelled":
                    await executor._mark_version_cancelled(proj_id, ver, tenant_id=tid)
                else:
                    await executor._revert_version_to_pending(proj_id, ver, tenant_id=tid)

        await asyncio.gather(_tx_a_hold_shot_then_probe_version(), _tx_b_executor_path())
        assert tx_a_done.is_set()

        async with factory() as s:
            bind_session_tenant(s, tid)
            repo = VideoShotRepository(s, tenant_id=tid)
            final_shot = await repo.get_shot(proj_id, shot_id, include_archived=True)
            final_ver = await repo.get_shot_version(ver_id)
            assert final_shot is not None and final_ver is not None
            assert final_shot.status == final_ver.status
            expected = {
                "failed": ShotStatus.FAILED,
                "cancelled": ShotStatus.CANCELLED,
                "revert_pending": ShotStatus.PENDING,
            }[mode]
            assert final_ver.status is expected
    finally:
        await engine.dispose()


async def test_w5_fix5_dead_letter_and_cancel_project_lock_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """dead_letter_shot_version locks project -> shot -> version; cancel_project locks shot before version."""
    engine = create_async_engine(_conc_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        tid, proj_id, shot_id, ver_id = await _seed_single_pending_shot(factory)

        # Part 1: hold shot lock in Tx A while Tx B runs dead_letter_shot_version;
        # Tx A must be able to lock shot_version without hitting lock_timeout/deadlock.
        tx_a_holding_shot = asyncio.Event()

        async def _tx_a_probe() -> None:
            async with factory() as s, s.begin():
                bind_session_tenant(s, tid)
                await s.execute(text("SET LOCAL lock_timeout = '400ms'"))
                repo = VideoShotRepository(s, tenant_id=tid)
                assert await repo.get_shot(proj_id, shot_id, for_update=True) is not None
                tx_a_holding_shot.set()
                await asyncio.sleep(0.25)
                assert await repo.get_shot_version(ver_id, for_update=True) is not None

        async def _tx_b_dead_letter() -> None:
            await asyncio.wait_for(tx_a_holding_shot.wait(), timeout=5.0)
            async with factory() as s, s.begin():
                bind_session_tenant(s, tid)
                with tenant_scope(tid):
                    await dead_letter_shot_version(
                        s,
                        tenant_id=tid,
                        project_id=proj_id,
                        shot_version_id=ver_id,
                        shot_id=shot_id,
                        error_code="TEST_DL",
                        error_detail="Simulated dead letter",
                    )

        await asyncio.gather(_tx_a_probe(), _tx_b_dead_letter())

        async with factory() as s:
            bind_session_tenant(s, tid)
            repo = VideoShotRepository(s, tenant_id=tid)
            dl_shot = await repo.get_shot(proj_id, shot_id, include_archived=True)
            dl_ver = await repo.get_shot_version(ver_id)
            assert dl_shot is not None and dl_ver is not None
            assert dl_shot.status is ShotStatus.FAILED
            assert dl_ver.status is ShotStatus.FAILED

        # Part 2: cancel_project on a PENDING shot must acquire get_shot(for_update=True)
        # before update_shot_version (verified by call sequence recorder).
        tid2, proj_id2, shot_id2, ver_id2 = await _seed_single_pending_shot(factory)
        ops: list[tuple[str, UUID]] = []
        orig_get_shot = VideoShotRepository.get_shot
        orig_update_ver = VideoShotRepository.update_shot_version

        async def _rec_get_shot(self: VideoShotRepository, *args: Any, **kwargs: Any) -> Any:
            if kwargs.get("for_update") and len(args) >= 2 and args[1] == shot_id2:
                ops.append(("lock_shot", args[1]))
            return await orig_get_shot(self, *args, **kwargs)

        async def _rec_update_ver(
            self: VideoShotRepository, version_id: UUID, *args: Any, **kwargs: Any
        ) -> Any:
            if version_id == ver_id2:
                ops.append(("update_version", version_id))
            return await orig_update_ver(self, version_id, *args, **kwargs)

        monkeypatch.setattr(VideoShotRepository, "get_shot", _rec_get_shot)
        monkeypatch.setattr(VideoShotRepository, "update_shot_version", _rec_update_ver)

        async with factory() as s, s.begin():
            bind_session_tenant(s, tid2)
            await VideoShotService(s, tenant_id=tid2).cancel_project(proj_id2)

        assert ops == [("lock_shot", shot_id2), ("update_version", ver_id2)], ops
    finally:
        await engine.dispose()


async def test_w5_fix5_tx2_cancelled_by_batch_persists_settled_credits_and_artifacts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When cancel_batch cancels a version before Tx 2, status stays CANCELLED while settled credits and artifacts backfill."""
    from datetime import UTC, datetime
    from uuid import uuid4

    from sqlalchemy import update

    from app.adapters.db.batch_quota_models import VideoBatchRecord
    from app.adapters.db.points_ledger_repository import PointsLedgerRepository
    from app.adapters.db.video_project_models import VideoProjectRecord
    from app.application.video_batches import cancel_batch
    from app.application.video_shots import GENERATE_ALL_QUEUE_KEY
    from app.application.video_stream_events import VideoStreamEventService
    from app.domain.video.stream_events import EVENT_SHOT_SUCCEEDED

    async def _allow_paid(_op: str) -> None:
        return None

    monkeypatch.setattr("app.application.video_shot_executor.ensure_paid_calls_enabled", _allow_paid)
    engine = create_async_engine(_conc_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as s, s.begin():
            tid = await _seed_tenant_with_credits(s, credits=50_000)
            sb_id, src_id, snap_id, _fact, _pf = await _seed_storyboard(
                s, tid, shot_count=5, shot_duration=3
            )
            svc = VideoShotService(s, tenant_id=tid)
            proj, shots = await svc.create_project_from_storyboard(
                StoryboardProjectCreateCommand(
                    storyboard_id=sb_id,
                    title="W5-FIX5 Tx2 cancel_batch backfill",
                    brief={
                        "voice_id": "voice-uniform-1",
                        "tts_speed": 1.0,
                        "aspect_ratio": "9:16",
                        "selling_points": ["12 hours insulation"],
                        "usage_scene": "commute",
                        "tone": "warm",
                    },
                    target_duration_seconds=15,
                    skip_script_gate=True,
                )
            )
            batch_id = uuid4()
            now = datetime.now(UTC)
            s.add(
                VideoBatchRecord(
                    id=batch_id,
                    tenant_id=tid,
                    product_id=src_id,
                    fact_snapshot_id=snap_id,
                    title="W5-FIX5 cancel batch",
                    status="running",
                    target_duration_seconds=15,
                    variant_count=1,
                    sell_price_card_version="sell-provisional-v2",
                    created_at=now,
                    updated_at=now,
                )
            )
            await s.flush()
            queued_shot_id = shots[1].id
            updated_brief = {
                **(proj.brief if isinstance(proj.brief, dict) else {}),
                GENERATE_ALL_QUEUE_KEY: {"shot_ids": [str(queued_shot_id)], "paused_reason": None},
            }
            await s.execute(
                update(VideoProjectRecord)
                .where(VideoProjectRecord.id == proj.id)
                .values(batch_id=batch_id, brief=updated_brief)
            )
            dispatched = await svc.dispatch_shot_generation(proj.id, shots[0].id)
            proj_id = proj.id
            shot_id = dispatched.shot.id
            ver_id = dispatched.version.id

        executor = _make_executor(factory, tmp_path, tid)
        orig_ledger_totals = executor._ledger_credit_totals
        cancel_finished_at_holder: list[datetime | None] = []
        tx2_lock_order: list[str] = []
        orig_get_shot = VideoShotRepository.get_shot
        orig_get_shot_ver = VideoShotRepository.get_shot_version
        orig_update_ver = VideoShotRepository.update_shot_version
        in_tx2 = False

        async def _cancel_right_before_tx2(
            target_project_id: UUID,
            target_version_id: UUID,
            *,
            tenant_id: UUID | None = None,
        ) -> tuple[int, int, int]:
            nonlocal in_tx2
            totals = await orig_ledger_totals(
                target_project_id, target_version_id, tenant_id=tenant_id
            )
            async with factory() as s_cancel, s_cancel.begin():
                bind_session_tenant(s_cancel, tid)
                await cancel_batch(s_cancel, tenant_id=tid, batch_id=batch_id)
                cancelled_ver = await VideoShotRepository(s_cancel, tenant_id=tid).get_shot_version(
                    ver_id
                )
                assert cancelled_ver is not None and cancelled_ver.status is ShotStatus.CANCELLED
                cancel_finished_at_holder.append(cancelled_ver.finished_at)
            in_tx2 = True
            return totals

        async def _rec_get_shot(self: VideoShotRepository, *args: Any, **kwargs: Any) -> Any:
            if in_tx2 and kwargs.get("for_update") and len(args) >= 2 and args[1] == shot_id:
                tx2_lock_order.append("lock_shot")
            return await orig_get_shot(self, *args, **kwargs)

        async def _rec_get_ver(self: VideoShotRepository, version_id: UUID, *args: Any, **kwargs: Any) -> Any:
            if in_tx2 and kwargs.get("for_update") and version_id == ver_id:
                tx2_lock_order.append("lock_version")
            return await orig_get_shot_ver(self, version_id, *args, **kwargs)

        async def _rec_upd_ver(self: VideoShotRepository, version_id: UUID, *args: Any, **kwargs: Any) -> Any:
            if in_tx2 and version_id == ver_id:
                tx2_lock_order.append("update_version")
            return await orig_update_ver(self, version_id, *args, **kwargs)

        monkeypatch.setattr(executor, "_ledger_credit_totals", _cancel_right_before_tx2)
        monkeypatch.setattr(VideoShotRepository, "get_shot", _rec_get_shot)
        monkeypatch.setattr(VideoShotRepository, "get_shot_version", _rec_get_ver)
        monkeypatch.setattr(VideoShotRepository, "update_shot_version", _rec_upd_ver)

        with tenant_scope(tid):
            result_ver = await executor.execute_shot_version(proj_id, ver_id, tenant_id=tid)

        assert result_ver.status is ShotStatus.CANCELLED
        assert tx2_lock_order[:2] == ["lock_shot", "lock_version"], tx2_lock_order

        async with factory() as s:
            bind_session_tenant(s, tid)
            shot_repo = VideoShotRepository(s, tenant_id=tid)
            final_shot = await shot_repo.get_shot(proj_id, shot_id, include_archived=True)
            final_ver = await shot_repo.get_shot_version(ver_id)
            _act_cr, settled_cr, released_cr = await PointsLedgerRepository(
                s, tenant_id=tid
            ).get_shot_version_credit_totals(proj_id, ver_id)
            events = await VideoStreamEventService(s, tenant_id=tid).list_after(proj_id)
            queued_vers = await shot_repo.list_shot_versions(proj_id, queued_shot_id)

        assert final_shot is not None and final_ver is not None
        assert final_ver.status is ShotStatus.CANCELLED
        assert final_shot.status is ShotStatus.CANCELLED
        assert settled_cr > 0
        assert final_ver.credits_settled == settled_cr
        assert final_ver.credits_released == released_cr
        assert final_ver.clip_storage_path
        assert final_ver.tts_storage_path
        assert final_ver.finished_at is not None
        if cancel_finished_at_holder and cancel_finished_at_holder[0] is not None:
            assert final_ver.finished_at == cancel_finished_at_holder[0]
        assert not [e for e in events if e.event_type == EVENT_SHOT_SUCCEEDED]
        assert queued_vers == []
    finally:
        await engine.dispose()
