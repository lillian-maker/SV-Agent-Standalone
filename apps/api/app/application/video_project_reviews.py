import hashlib
import json
import os
import tempfile
import zipfile
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.video_project_repository import VideoProjectRepository
from app.application.video_project_executor import target_video_duration
from app.domain.video.projects import VideoProject
from app.domain.video.review import (
    ReviewCheck,
    ReviewFacts,
    ReviewThresholds,
    evaluate_review,
)
from app.domain.video.scenes import SceneKey
from app.ports.media_review import MediaContactSheet
from app.ports.object_store import ObjectStore

_HUMAN_REVIEW_EVENT = "video.project.human_reviewed"


class VideoProjectReviewNotFound(Exception):
    code = "VIDEO_PROJECT_NOT_FOUND"


class ReviewGateBlocked(Exception):
    code = "REVIEW_GATE_BLOCKED"


class ReviewBundleUnavailable(Exception):
    code = "REVIEW_BUNDLE_UNAVAILABLE"


@dataclass(frozen=True, slots=True)
class VideoProjectReview:
    project_id: UUID
    scene_key: str
    verdict: str
    checks: tuple[ReviewCheck, ...]
    facts: ReviewFacts
    human_review: dict[str, Any] | None
    receipts: tuple[dict[str, Any], ...]
    artifact_present: bool
    subtitle_present: bool
    created_at: datetime


class VideoProjectReviewService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        output_root: Path,
        thresholds: ReviewThresholds,
        contact_sheet: MediaContactSheet,
        object_store: ObjectStore | None = None,
    ) -> None:
        self._repository = VideoProjectRepository(session)
        self._output_root = output_root.resolve()
        self._thresholds = thresholds
        self._contact_sheet = contact_sheet
        self._object_store = object_store

    async def _resolve_path(self, storage_path: object) -> Path | None:
        local = _resolve(storage_path, self._output_root)
        if local is not None:
            return local
        if self._object_store is not None and isinstance(storage_path, str) and storage_path:
            return await self._object_store.materialize(storage_path)
        return None

    async def get(self, project_id: UUID) -> VideoProjectReview:
        project = await self._repository.get(project_id)
        if project is None:
            raise VideoProjectReviewNotFound("The video project does not exist.")
        receipts = await self._repository.list_provider_events(project_id)
        receipt_payloads = tuple(
            {
                key: value
                for key, value in record.payload.items()
                if key not in {"task_id", "input_digest"}
            }
            for record in receipts
        )
        review_events = await self._repository.list_events(
            project_id,
            event_types=(_HUMAN_REVIEW_EVENT,),
            limit=1,
        )
        human_review = dict(review_events[-1].payload) if review_events else None
        data = _assemble_data(project)
        artifact = await self._resolve_path(data.get("storage_path"))
        subtitle = await self._resolve_path(data.get("subtitle_path"))
        artifact_present = artifact is not None
        artifact_sha256_matches = False
        if artifact is not None:
            recorded = data.get("sha256")
            artifact_sha256_matches = isinstance(recorded, str) and _sha256(artifact) == recorded
        quality = data.get("quality")
        quality = quality if isinstance(quality, dict) else {}
        duration = _number(data.get("duration_seconds"))
        facts = ReviewFacts(
            target_duration_seconds=target_video_duration(project),
            duration_seconds=duration,
            has_audio=_boolean(data.get("has_audio")),
            has_subtitles=data.get("has_subtitles") is True,
            subtitle_cue_count=_integer(data.get("subtitle_cue_count")) or 0,
            audio_truncated=data.get("audio_truncated") is True,
            quality_available=quality.get("available") is True,
            mean_volume_db=_number(quality.get("mean_volume_db")),
            max_volume_db=_number(quality.get("max_volume_db")),
            silence_seconds=_number(quality.get("silence_seconds")),
            black_seconds=_number(quality.get("black_seconds")),
            failed_steps=sum(1 for step in project.steps if step.status.value == "failed"),
            receipt_count=len(receipt_payloads),
            receipts_redacted=all(
                "task_id" not in payload and "input_digest" not in payload
                for payload in receipt_payloads
            ),
            artifact_present=artifact_present,
            artifact_sha256_matches=artifact_sha256_matches,
        )
        evaluation = evaluate_review(
            facts,
            self._thresholds,
            allow_silent=project.scene is SceneKey.FAST_MODE,
        )
        return VideoProjectReview(
            project_id=project.id,
            scene_key=project.scene.value,
            verdict=evaluation.verdict,
            checks=evaluation.checks,
            facts=facts,
            human_review=human_review,
            receipts=receipt_payloads,
            artifact_present=artifact_present,
            subtitle_present=subtitle is not None,
            created_at=datetime.now(UTC),
        )

    async def record_human_review(
        self,
        project_id: UUID,
        *,
        reviewer: str,
        decision: str,
        notes: str | None,
    ) -> VideoProjectReview:
        review = await self.get(project_id)
        if decision == "pass" and review.verdict == "fail":
            raise ReviewGateBlocked(
                "The technical review gate has failures; record revise or reject."
            )
        await self._repository.append_event(
            project_id,
            _HUMAN_REVIEW_EVENT,
            {
                "reviewer": reviewer.strip(),
                "decision": decision,
                "notes": (notes or "").strip(),
                "technical_verdict": review.verdict,
            },
        )
        return await self.get(project_id)

    async def bundle(self, project_id: UUID) -> Path:
        review = await self.get(project_id)
        project = await self._repository.get(project_id)
        if project is None:
            raise VideoProjectReviewNotFound("The video project does not exist.")
        data = _assemble_data(project)
        artifact = await self._resolve_path(data.get("storage_path"))
        if artifact is None:
            raise ReviewBundleUnavailable("The assembled artifact is unavailable.")
        subtitle = await self._resolve_path(data.get("subtitle_path"))
        artifact_digest = _sha256(artifact)
        cached_contact = artifact.parent / f".contact-sheet-{artifact_digest[:16]}.jpg"
        with tempfile.TemporaryDirectory(prefix=".review-") as work_dir:
            if cached_contact.is_file() and cached_contact.stat().st_size > 0:
                contact = cached_contact
            else:
                generated = await self._contact_sheet.create(
                    artifact,
                    Path(work_dir) / "contact-sheet.jpg",
                )
                try:
                    temp_cache = artifact.parent / f".contact-sheet-{os.getpid()}-{id(generated)}.tmp"
                    temp_cache.write_bytes(generated.read_bytes())
                    temp_cache.replace(cached_contact)
                    contact = cached_contact
                except OSError:
                    contact = generated
            descriptor, zip_path = tempfile.mkstemp(
                prefix=f"review-{project_id}-",
                suffix=".zip",
            )
            os.close(descriptor)
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.write(artifact, "final.mp4")
                if subtitle is not None:
                    archive.write(subtitle, "captions.srt")
                archive.write(contact, "contact-sheet.jpg")
                archive.writestr(
                    "review.json",
                    json.dumps(_review_payload(review), ensure_ascii=False, indent=2),
                )
                archive.writestr(
                    "receipts.json",
                    json.dumps(list(review.receipts), ensure_ascii=False, indent=2),
                )
                archive.writestr(
                    "project.json",
                    json.dumps(
                        {
                            "id": str(project.id),
                            "scene_key": project.scene.value,
                            "title": project.title,
                            "brief": project.brief,
                            "status": project.status.value,
                            "steps": [step.to_dict() for step in project.steps],
                        },
                        ensure_ascii=False,
                        indent=2,
                    ),
                )
            return Path(zip_path)


def _review_payload(review: VideoProjectReview) -> dict[str, Any]:
    return {
        "project_id": str(review.project_id),
        "scene_key": review.scene_key,
        "verdict": review.verdict,
        "checks": [asdict(check) for check in review.checks],
        "facts": asdict(review.facts),
        "human_review": review.human_review,
        "artifact_present": review.artifact_present,
        "subtitle_present": review.subtitle_present,
        "created_at": review.created_at.isoformat(),
    }


def _assemble_data(project: VideoProject) -> dict[str, Any]:
    for step in project.steps:
        if step.key.value != "assemble_final":
            continue
        output = step.output
        if not isinstance(output, dict):
            return {}
        data = output.get("data")
        return data if isinstance(data, dict) else {}
    return {}


def _resolve(storage_path: object, output_root: Path) -> Path | None:
    if not isinstance(storage_path, str) or not storage_path:
        return None
    candidate = (output_root / storage_path).resolve()
    if candidate.is_file() and candidate.is_relative_to(output_root):
        return candidate
    return None


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _number(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


def _integer(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return None
    return None


def _boolean(value: object) -> bool | None:
    return value if isinstance(value, bool) else None
