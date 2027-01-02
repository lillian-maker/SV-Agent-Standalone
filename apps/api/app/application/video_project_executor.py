import base64
import binascii
import hashlib
import inspect
import json
import logging
import shutil
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, Literal, cast
from urllib.parse import urlparse
from uuid import UUID

from app.adapters.connectors.ssrf import (
    SourceFetchBlocked,
    SsrfGuard,
    validate_motion_video_url,
)
from app.adapters.db.tenant_guard import get_active_tenant_id
from app.adapters.storage.tenant_paths import (
    extract_motion_key_from_cos_url,
    parse_tenant_motion_reference_key,
    resolve_within_subdir,
    tenant_project_relative_prefix,
    validate_project_storage_path,
)
from app.application.paid_calls_guard import ensure_paid_calls_enabled
from app.application.video_poll_service import (
    VideoPollFailed,
    VideoPollService,
    VideoPollTimeout,
)
from app.domain.billing.price_card import (
    DEFAULT_PRICE_CARD_VERSION,
    BillingOperation,
    PriceCardError,
    estimate_text_tokens,
    extract_text_usage_tokens,
    get_default_price_card_registry,
    normalize_image_resolution,
)
from app.domain.common.canonical import canonical_digest
from app.domain.scripts.models import ShotExecutionClassHint, VoiceoverMode
from app.domain.scripts.patterns import is_v2_pattern_key
from app.domain.tenancy.errors import TenantContextRequiredError
from app.domain.video.assets import AssetKind, StorageSyncState, VideoProjectAsset
from app.domain.video.budget import BudgetExceeded, BudgetLimits, assert_budget
from app.domain.video.consistency import (
    parse_shot_execution_class,
    resolve_shot_video_request,
)
from app.domain.video.contracts import video_model, video_route
from app.domain.video.fact_gate import (
    FactSnapshotBundle,
    build_degraded_fact_gate,
    validate_exempt_text_output,
    validate_script_step_output,
    validate_subtitle_cues,
    validate_voiceover_for_tts,
)
from app.domain.video.projects import (
    FactBindingMode,
    FactStateDegraded,
    VideoProject,
    VideoProjectStep,
)
from app.domain.video.prompt_compiler import (
    PromptCompileInput,
    compile_video_prompt,
    resolve_model_prompt_max_length,
)
from app.domain.video.scenes import (
    DEFAULT_TTS_MODEL,
    SceneKey,
    StepKey,
    scene_definition,
    scene_step_definition,
)
from app.domain.video.subject_prompt import (
    ProductSubjectSpec,
    build_product_subject_spec,
    compose_bound_video_prompt,
    resolve_locked_appearance_text,
)
from app.observability.logging import redact_text
from app.ports.image_provider import (
    ImageGenerationRequest,
    ImageGenerationResult,
    ImageProvider,
    ImageProviderError,
    ImageSubmission,
    ImageTaskProvider,
)
from app.ports.media_assembly import MediaAssembler, MediaAssemblyError, MediaAssemblyRequest
from app.ports.media_frames import MediaFrameError, MediaFrameExtractor
from app.ports.media_intake import (
    MediaIntake,
    MediaIntakeError,
    MediaProbe,
    MediaProbeError,
)
from app.ports.media_quality import MediaQualityError, MediaQualityProbe
from app.ports.object_store import ObjectStore, ObjectStoreError
from app.ports.pricing_and_credentials import CredentialResolverPort, PricingQuotePort
from app.ports.text_provider import (
    TextGenerationRequest,
    TextProvider,
    TextProviderError,
)
from app.ports.tts_provider import TtsProvider, TtsProviderError, TtsRequest
from app.ports.video_execution_hooks import CancellationCheck, StreamEventWriter
from app.ports.video_project_journal import (
    JournalSubmitBlocked,
    VideoProjectStepJournal,
)
from app.ports.video_provider import (
    VideoGenerationRequest,
    VideoProvider,
    VideoProviderError,
)


class StepBlocked(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        output: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.output = output


class StepExecutionFailed(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        output: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.output = output


class StepPollPending(Exception):
    """Internal control signal telling VideoProjectWorker to re-enqueue a poll."""

    def __init__(
        self,
        *,
        step_key: str,
        operation: Literal["video", "image"],
        task_id: str,
        poll_count: int,
        next_delay_seconds: float,
    ) -> None:
        super().__init__(
            f"{operation} task {task_id} is still running after poll {poll_count}"
        )
        self.step_key = step_key
        self.operation = operation
        self.task_id = task_id
        self.poll_count = poll_count
        self.next_delay_seconds = next_delay_seconds


_IMAGE_STEPS = {StepKey.KEYFRAME_IMAGES, StepKey.THUMBNAIL_IMAGES}
_TTS_DURATION_TOLERANCE_SECONDS = 1.0
LOGGER = logging.getLogger(__name__)
_GENERIC_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "items": {"type": "array", "items": {"type": "string"}},
        "notes": {"type": "string"},
    },
    "required": ["summary", "items", "notes"],
    "additionalProperties": False,
}
_SCRIPT_SCHEMA = {
    "type": "object",
    "properties": {
        "voiceover": {"type": "string"},
        "shots": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "index": {"type": "integer"},
                    "duration_seconds": {"type": "number"},
                    "visual": {"type": "string"},
                    "voiceover": {"type": "string"},
                },
                "required": [
                    "index",
                    "duration_seconds",
                    "visual",
                    "voiceover",
                ],
                "additionalProperties": False,
            },
        },
        "summary": {"type": "string"},
        "items": {"type": "array", "items": {"type": "string"}},
        "notes": {"type": "string"},
    },
    "required": ["voiceover", "shots", "summary", "items", "notes"],
    "additionalProperties": False,
}
_STORYBOARD_SCHEMA = {
    "type": "object",
    "properties": {
        "shots": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "index": {"type": "integer"},
                    "duration_seconds": {"type": "number"},
                    "visual": {"type": "string"},
                    "action": {"type": "string"},
                    "voiceover": {"type": "string"},
                    "camera": {"type": "string"},
                    "on_screen_text": {"type": "string"},
                },
                "required": [
                    "index",
                    "duration_seconds",
                    "visual",
                    "voiceover",
                    "camera",
                    "on_screen_text",
                ],
                "additionalProperties": False,
            },
        },
        "notes": {"type": "string"},
    },
    "required": ["shots", "notes"],
    "additionalProperties": False,
}
_VIDEO_ANALYSIS_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "shots": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "index": {"type": "integer"},
                    "start_seconds": {"type": "number"},
                    "end_seconds": {"type": "number"},
                    "description": {"type": "string"},
                    "on_screen_text": {"type": "string"},
                },
                "required": [
                    "index",
                    "start_seconds",
                    "end_seconds",
                    "description",
                    "on_screen_text",
                ],
                "additionalProperties": False,
            },
        },
        "key_visuals": {"type": "array", "items": {"type": "string"}},
        "notes": {"type": "string"},
    },
    "required": ["summary", "shots", "key_visuals", "notes"],
    "additionalProperties": False,
}
_CHARACTER_IDENTITY_SCHEMA = {
    "type": "object",
    "properties": {
        "character_name": {"type": "string"},
        "appearance": {"type": "string"},
        "wardrobe": {"type": "string"},
        "voice": {"type": "string"},
        "constraints": {"type": "array", "items": {"type": "string"}},
        "notes": {"type": "string"},
    },
    "required": [
        "character_name",
        "appearance",
        "wardrobe",
        "voice",
        "constraints",
        "notes",
    ],
    "additionalProperties": False,
}
_VLOG_STRATEGY_SCHEMA = {
    "type": "object",
    "properties": {
        "concept": {"type": "string"},
        "locations": {"type": "array", "items": {"type": "string"}},
        "product_views": {
            "type": "array",
            "items": {"type": "string"},
            "minItems": 6,
            "maxItems": 6,
        },
        "shot_list": {"type": "array", "items": {"type": "string"}},
        "notes": {"type": "string"},
    },
    "required": ["concept", "locations", "product_views", "shot_list", "notes"],
    "additionalProperties": False,
}
_AUDIT_SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["pass", "warn", "fail"]},
        "summary": {"type": "string"},
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "category": {"type": "string"},
                    "severity": {
                        "type": "string",
                        "enum": ["info", "warn", "fail"],
                    },
                    "detail": {"type": "string"},
                },
                "required": ["category", "severity", "detail"],
                "additionalProperties": False,
            },
        },
        "notes": {"type": "string"},
    },
    "required": ["verdict", "summary", "findings", "notes"],
    "additionalProperties": False,
}
_FAST_SCHEMA = {
    "type": "object",
    "properties": {
        "prompt": {"type": "string"},
        "duration_seconds": {"type": "integer"},
        "resolution": {"type": "string"},
        "aspect_ratio": {"type": "string"},
    },
    "required": ["prompt", "duration_seconds", "resolution", "aspect_ratio"],
    "additionalProperties": False,
}
_BOUND_SCRIPT_SCHEMA = {
    "type": "object",
    "properties": {
        "voiceover": {
            "type": "string",
            "description": "Exact space-joined concatenation of every shot's verbatim voiceover.",
        },
        "shots": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "index": {"type": "integer"},
                    "duration_seconds": {"type": "number"},
                    "visual": {"type": "string"},
                    "voiceover": {
                        "type": "string",
                        "description": (
                            "Must copy exactly one item verbatim from this shot's "
                            "product_claims (no paraphrasing, abbreviating, combining "
                            "multiple claims, or adding trailing punctuation)."
                        ),
                    },
                    "product_claims": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": (
                            "Exact verbatim confirmed product fact claim strings referenced "
                            "in this shot."
                        ),
                    },
                    "supported_fact_ids": {"type": "array", "items": {"type": "string"}},
                },
                "required": [
                    "index",
                    "duration_seconds",
                    "visual",
                    "voiceover",
                    "product_claims",
                    "supported_fact_ids",
                ],
                "additionalProperties": False,
            },
        },
        "summary": {"type": "string"},
        "items": {"type": "array", "items": {"type": "string"}},
        "notes": {"type": "string"},
    },
    "required": ["voiceover", "shots", "summary", "items", "notes"],
    "additionalProperties": False,
}
_BOUND_STORYBOARD_SCHEMA = {
    "type": "object",
    "properties": {
        "shots": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "index": {"type": "integer"},
                    "duration_seconds": {"type": "number"},
                    "visual": {"type": "string"},
                    "action": {"type": "string"},
                    "voiceover": {
                        "type": "string",
                        "description": (
                            "Must preserve the approved script shot voiceover verbatim and "
                            "equal one item in this shot's product_claims (no paraphrasing, "
                            "abbreviating, combining, or trailing punctuation)."
                        ),
                    },
                    "camera": {"type": "string"},
                    "on_screen_text": {
                        "type": "string",
                        "description": (
                            "Must match one item in this shot's product_claims verbatim "
                            "without paraphrasing or trailing punctuation."
                        ),
                    },
                    "product_claims": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": (
                            "Exact verbatim confirmed product fact claim strings referenced "
                            "in this shot."
                        ),
                    },
                    "supported_fact_ids": {"type": "array", "items": {"type": "string"}},
                },
                "required": [
                    "index",
                    "duration_seconds",
                    "visual",
                    "voiceover",
                    "camera",
                    "on_screen_text",
                    "product_claims",
                    "supported_fact_ids",
                ],
                "additionalProperties": False,
            },
        },
        "notes": {"type": "string"},
    },
    "required": ["shots", "notes"],
    "additionalProperties": False,
}
_VOICEOVER_SEGMENT_SCHEMA = {
    "type": "array",
    "description": (
        "Ordered segments whose concatenation equals voiceover. "
        "Use kind='connective' for natural non-claim phrasing (no digits, numbers, "
        "unbound efficacy/material/certification words, or comparatives) and "
        "kind='claim' with fact_id for exact verbatim confirmed facts."
    ),
    "items": {
        "type": "object",
        "properties": {
            "kind": {"type": "string", "enum": ["connective", "claim"]},
            "text": {"type": "string"},
            "fact_id": {"type": ["string", "null"]},
        },
        "required": ["kind", "text"],
        "additionalProperties": False,
    },
}
_SHOT_CLASS_ENUM = [item.value for item in ShotExecutionClassHint]
_BOUND_EMBEDDED_SCRIPT_SCHEMA = {
    "type": "object",
    "properties": {
        "voiceover_mode": {"type": "string", "enum": ["embedded_claim"]},
        "voiceover": {
            "type": "string",
            "description": "Space-joined concatenation of every shot's voiceover.",
        },
        "shots": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "index": {"type": "integer"},
                    "duration_seconds": {"type": "number"},
                    "purpose": {"type": "string"},
                    "recommended_shot_class": {"type": "string", "enum": _SHOT_CLASS_ENUM},
                    "visual": {"type": "string"},
                    "action": {"type": "string"},
                    "camera": {"type": "string"},
                    "voiceover": {
                        "type": "string",
                        "description": (
                            "Natural spoken line built by concatenating voiceover_segments. "
                            "Keep every claim segment verbatim without rewriting."
                        ),
                    },
                    "voiceover_segments": _VOICEOVER_SEGMENT_SCHEMA,
                    "product_claims": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                    "supported_fact_ids": {"type": "array", "items": {"type": "string"}},
                },
                "required": [
                    "index",
                    "duration_seconds",
                    "visual",
                    "action",
                    "camera",
                    "voiceover",
                    "voiceover_segments",
                    "product_claims",
                    "supported_fact_ids",
                ],
                "additionalProperties": False,
            },
        },
        "summary": {"type": "string"},
        "items": {"type": "array", "items": {"type": "string"}},
        "notes": {"type": "string"},
    },
    "required": ["voiceover_mode", "voiceover", "shots", "summary", "items", "notes"],
    "additionalProperties": False,
}
_BOUND_EMBEDDED_STORYBOARD_SCHEMA = {
    "type": "object",
    "properties": {
        "voiceover_mode": {"type": "string", "enum": ["embedded_claim"]},
        "shots": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "index": {"type": "integer"},
                    "duration_seconds": {"type": "number"},
                    "purpose": {"type": "string"},
                    "recommended_shot_class": {"type": "string", "enum": _SHOT_CLASS_ENUM},
                    "visual": {"type": "string"},
                    "action": {"type": "string"},
                    "camera": {"type": "string"},
                    "voiceover": {
                        "type": "string",
                        "description": "Preserve approved script shot voiceover verbatim.",
                    },
                    "voiceover_segments": _VOICEOVER_SEGMENT_SCHEMA,
                    "on_screen_text": {
                        "type": "string",
                        "description": (
                            "Confirmed claim text or clean non-claim connective hook "
                            "with zero invented facts or numbers."
                        ),
                    },
                    "product_claims": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                    "supported_fact_ids": {"type": "array", "items": {"type": "string"}},
                },
                "required": [
                    "index",
                    "duration_seconds",
                    "visual",
                    "action",
                    "camera",
                    "voiceover",
                    "voiceover_segments",
                    "on_screen_text",
                    "product_claims",
                    "supported_fact_ids",
                ],
                "additionalProperties": False,
            },
        },
        "notes": {"type": "string"},
    },
    "required": ["voiceover_mode", "shots", "notes"],
    "additionalProperties": False,
}
_BOUND_FAST_SCHEMA = {
    "type": "object",
    "properties": {
        "prompt": {"type": "string"},
        "duration_seconds": {"type": "integer"},
        "resolution": {"type": "string"},
        "aspect_ratio": {"type": "string"},
        "product_claims": {"type": "array", "items": {"type": "string"}},
        "supported_fact_ids": {"type": "array", "items": {"type": "string"}},
    },
    "required": [
        "prompt",
        "duration_seconds",
        "resolution",
        "aspect_ratio",
        "product_claims",
        "supported_fact_ids",
    ],
    "additionalProperties": False,
}
_VIDEO_PROMPT_SCHEMA = {
    "type": "object",
    "properties": {
        "prompt": {"type": "string"},
        "notes": {"type": "string"},
    },
    "required": ["prompt", "notes"],
    "additionalProperties": False,
}


class VideoProjectStepExecutor:
    def __init__(
        self,
        *,
        text_provider: TextProvider,
        video_provider: VideoProvider,
        image_provider: ImageProvider | None = None,
        image_task_provider: ImageTaskProvider | None = None,
        image_model: str = "OG:image2_high",
        tts_provider: TtsProvider | None = None,
        tts_model: str = DEFAULT_TTS_MODEL,
        default_voice_id: str = "",
        english_tts_provider: TtsProvider | None = None,
        default_english_voice_id: str = "501009",
        intake: MediaIntake,
        probe: MediaProbe,
        assembler: MediaAssembler,
        journal: VideoProjectStepJournal,
        output_root: Path,
        frame_extractor: MediaFrameExtractor | None = None,
        quality_probe: MediaQualityProbe | None = None,
        budget_limits: BudgetLimits | None = None,
        object_store: ObjectStore | None = None,
        poll_interval_seconds: float = 5.0,
        max_polls: int = 120,
        requeue_on_poll_pending: bool = False,
        max_polls_per_invocation: int = 1,
        image_poll_interval_seconds: float = 5.0,
        image_max_polls: int = 120,
        ssrf_guard: SsrfGuard | None = None,
        tenant_id: UUID | None = None,
        require_tenant_for_paths: bool = False,
        fact_loader: Callable[[VideoProject], Awaitable[FactSnapshotBundle | None]] | None = None,
        motion_reference_presign_ttl_seconds: int = 900,
        motion_preset_scope_loader: Callable[[str], Awaitable[str | None]] | None = None,
        reused_asset_validator: Callable[[UUID, str], Awaitable[tuple[bool, str | None]]]
        | None = None,
        cancellation_check: CancellationCheck | None = None,
        stream_event_writer: StreamEventWriter | None = None,
        pricing_quote_port: PricingQuotePort | None = None,
        credential_resolver_port: CredentialResolverPort | None = None,
    ) -> None:
        self.text_provider = text_provider
        self.video_provider = video_provider
        self.image_provider = image_provider
        self.image_task_provider = image_task_provider
        self.image_model = image_model
        self.tts_provider = tts_provider
        self.tts_model = tts_model
        self.default_voice_id = default_voice_id
        self.english_tts_provider = english_tts_provider
        self.default_english_voice_id = default_english_voice_id
        self.intake = intake
        self.probe = probe
        self.assembler = assembler
        self.journal = journal
        self.output_root = output_root
        self.frame_extractor = frame_extractor
        self.quality_probe = quality_probe
        self.budget_limits = budget_limits or BudgetLimits()
        self.object_store = object_store
        self.poll_interval_seconds = poll_interval_seconds
        self.max_polls = max_polls
        self.requeue_on_poll_pending = requeue_on_poll_pending
        self.max_polls_per_invocation = max(1, max_polls_per_invocation)
        self.image_poll_interval_seconds = image_poll_interval_seconds
        self.image_max_polls = max(1, image_max_polls)
        self.ssrf_guard = ssrf_guard or SsrfGuard()
        self.tenant_id = tenant_id
        self.require_tenant_for_paths = require_tenant_for_paths
        self.fact_loader = fact_loader
        self.motion_reference_presign_ttl_seconds = min(
            max(60, motion_reference_presign_ttl_seconds),
            900,
        )
        self.motion_preset_scope_loader = motion_preset_scope_loader
        self.reused_asset_validator = reused_asset_validator
        self.cancellation_check = cancellation_check
        self.stream_event_writer = stream_event_writer
        self.pricing_quote_port = pricing_quote_port
        self.credential_resolver_port = credential_resolver_port

    def _effective_tenant_id(self) -> UUID | None:
        return self.tenant_id if self.tenant_id is not None else get_active_tenant_id()

    def _project_root(self, project_id: UUID) -> Path:
        tenant_id = self._effective_tenant_id()
        if tenant_id is not None:
            return self.output_root / tenant_project_relative_prefix(tenant_id, project_id)
        if self.require_tenant_for_paths:
            raise TenantContextRequiredError(
                "A tenant context is required to resolve project storage paths."
            )
        return self.output_root / str(project_id)

    async def _sync_to_object_store(
        self,
        relative_path: str,
        local_path: Path,
        *,
        content_type: str,
        project_id: UUID | None = None,
        step_key: str | None = None,
    ) -> StorageSyncState:
        if self.object_store is None:
            return "local_only"
        try:
            await self.object_store.put_file(
                relative_path,
                local_path,
                content_type=content_type,
            )
            return (
                "synced"
                if getattr(self.object_store, "remote_enabled", True)
                else "local_only"
            )
        except ObjectStoreError as exc:
            LOGGER.warning(
                "object store sync failed; storage_sync=local_only_degraded",
                extra={
                    "event": "object_store_sync_degraded",
                    "storage_sync": "local_only_degraded",
                    "project_id": str(project_id) if project_id is not None else None,
                    "step": step_key,
                    "relative_path": relative_path,
                    "error_code": exc.code,
                    "error_detail": redact_text(str(exc))[:500],
                },
            )
            if project_id is not None and step_key is not None:
                record_degraded = getattr(self.journal, "record_storage_degraded", None)
                if callable(record_degraded):
                    await record_degraded(
                        project_id,
                        step_key,
                        {
                            "relative_path": relative_path,
                            "storage_sync": "local_only_degraded",
                            "error_code": exc.code,
                            "error_detail": redact_text(str(exc))[:500],
                        },
                    )
            return "local_only_degraded"

    async def _materialize_path(
        self,
        storage_path: str,
        *,
        project_id: UUID | None = None,
    ) -> Path | None:
        tenant_id = self._effective_tenant_id()
        expected_subdir: str | None = None
        if tenant_id is not None and project_id is not None:
            safe_rel = validate_project_storage_path(
                storage_path,
                tenant_id=tenant_id,
                project_id=project_id,
            )
            if safe_rel is None:
                return None
            storage_path = safe_rel
            expected_subdir = (
                f"tenants/{tenant_id}/{project_id}"
                if safe_rel.startswith("tenants/")
                else f"{project_id}"
            )
        root = self.output_root.resolve()
        candidate = (root / storage_path).resolve()
        if expected_subdir is not None:
            local = resolve_within_subdir(root, expected_subdir, root / storage_path)
            if local is not None:
                return local
        elif candidate.is_file() and candidate.is_relative_to(root):
            return candidate
        if self.object_store is None:
            return None
        materialized = await self.object_store.materialize(storage_path)
        if materialized is None:
            return None
        if expected_subdir is not None:
            return resolve_within_subdir(root, expected_subdir, materialized)
        resolved = materialized.resolve()
        if resolved.is_file() and resolved.is_relative_to(root):
            return resolved
        return None

    async def _resolve_asset_path(
        self,
        asset: VideoProjectAsset,
        *,
        project_id: UUID | None = None,
    ) -> Path | None:
        return await self._materialize_path(asset.storage_path, project_id=project_id)

    async def _resolve_clip_paths(self, project: VideoProject) -> list[Path]:
        paths: list[Path] = []
        for item in project.steps:
            output = item.output
            if not isinstance(output, dict):
                continue
            data = output.get("data")
            if not isinstance(data, dict):
                continue
            storage_path = data.get("storage_path")
            if not isinstance(storage_path, str) or "clips/" not in storage_path:
                continue
            candidate = await self._materialize_path(storage_path, project_id=project.id)
            if candidate is not None:
                paths.append(candidate)
        return paths

    async def _resolve_voiceover_path(self, project: VideoProject) -> Path | None:
        for item in reversed(project.steps):
            output = item.output
            if not isinstance(output, dict):
                continue
            data = output.get("data")
            if not isinstance(data, dict):
                continue
            storage_path = data.get("storage_path")
            if not isinstance(storage_path, str) or "audio/" not in storage_path:
                continue
            candidate = await self._materialize_path(storage_path, project_id=project.id)
            if candidate is not None:
                return candidate
        return None

    async def _resolve_first_image_data_uri(self, project: VideoProject) -> str | None:
        for item in reversed(project.steps[: project.current_step_index]):
            output = item.output
            if not isinstance(output, dict):
                continue
            data = output.get("data")
            if not isinstance(data, dict):
                continue
            images = data.get("images")
            if not isinstance(images, list):
                continue
            for image in images:
                if not isinstance(image, dict):
                    continue
                storage_path = image.get("storage_path")
                if not isinstance(storage_path, str):
                    continue
                candidate = await self._materialize_path(storage_path, project_id=project.id)
                if candidate is None:
                    continue
                payload = candidate.read_bytes()
                if len(payload) > 10 * 1024 * 1024:
                    continue
                mime_type = str(image.get("mime_type") or _sniff_image_mime(payload))
                encoded = base64.b64encode(payload).decode("ascii")
                return f"data:{mime_type};base64,{encoded}"
        reused_assets = project.brief.get("reused_assets")
        if isinstance(reused_assets, list):
            for entry in reused_assets:
                if not isinstance(entry, dict) or entry.get("role") != "keyframe_reference":
                    continue
                raw_asset_id = entry.get("asset_id")
                raw_source_project_id = entry.get("source_project_id")
                raw_object_key = entry.get("object_key")
                if not (
                    isinstance(raw_asset_id, str)
                    and isinstance(raw_source_project_id, str)
                    and isinstance(raw_object_key, str)
                ):
                    continue
                try:
                    asset_uuid = UUID(raw_asset_id)
                    source_project_uuid = UUID(raw_source_project_id)
                except ValueError:
                    raise StepBlocked(
                        "MEDIA_ASSET_NOT_FOUND",
                        "Reused keyframe asset reference is invalid.",
                    )
                if self.reused_asset_validator is not None:
                    ok, block_code = await self.reused_asset_validator(
                        asset_uuid, "keyframe_reference"
                    )
                    if not ok:
                        raise StepBlocked(
                            block_code or "MEDIA_ASSET_RIGHTS_BLOCKED",
                            "Reused keyframe asset is no longer eligible for execution.",
                        )
                candidate = await self._materialize_path(
                    raw_object_key, project_id=source_project_uuid
                )
                if candidate is None:
                    raise StepBlocked(
                        "MEDIA_ASSET_UNAVAILABLE",
                        "Reused keyframe asset file is unavailable.",
                    )
                payload = candidate.read_bytes()
                if len(payload) > 10 * 1024 * 1024:
                    continue
                mime_type = str(entry.get("mime_type") or _sniff_image_mime(payload))
                encoded = base64.b64encode(payload).decode("ascii")
                return f"data:{mime_type};base64,{encoded}"
        return None

    async def _resolve_tts_output_from_receipt(
        self,
        receipt: dict[str, Any],
        *,
        fallback_text: str,
        fallback_voice_id: str,
        fallback_model: str,
        project_id: UUID | None = None,
    ) -> dict[str, Any] | None:
        storage_path = receipt.get("storage_path")
        sha256 = receipt.get("sha256")
        if not isinstance(storage_path, str) or not isinstance(sha256, str):
            return None
        path = await self._materialize_path(storage_path, project_id=project_id)
        if path is None:
            return None
        if hashlib.sha256(path.read_bytes()).hexdigest() != sha256:
            return None
        data = {
            "text": receipt.get("text", fallback_text),
            "voice_id": receipt.get("voice_id", fallback_voice_id),
            "storage_path": storage_path,
            "sha256": sha256,
            "size_bytes": receipt.get("size_bytes"),
            "mime_type": receipt.get("mime_type"),
            "duration_seconds": receipt.get("duration_seconds"),
            "target_duration_seconds": receipt.get("target_duration_seconds"),
        }
        return {
            "step": StepKey.TTS_AUDIO.value,
            "provider": receipt.get("provider", "tts"),
            "model": receipt.get("model", fallback_model),
            "data": data,
        }

    async def execute(self, project: VideoProject, step: VideoProjectStep) -> dict[str, Any]:
        return await self.execute_with_lease(project, step, lease_token=None)

    async def _load_bound_fact_bundle(
        self, project: VideoProject
    ) -> FactSnapshotBundle | None:
        raw_pending_pid = project.brief.get("pending_product_id")
        has_pending_product = (
            project.fact_binding_mode is FactBindingMode.EXEMPT
            and scene_definition(project.scene).fact_binding_required
            and isinstance(raw_pending_pid, str)
            and bool(raw_pending_pid.strip())
        )
        if has_pending_product:
            if self.fact_loader is None:
                raise StepBlocked(
                    "FACT_NOT_CONFIRMED",
                    "Pending product facts cannot be verified without a fact loader.",
                )
            bundle = await self.fact_loader(project)
            if bundle is None or not bundle.selected_facts:
                pid_label = raw_pending_pid.strip() if isinstance(raw_pending_pid, str) else ""
                raise StepBlocked(
                    "FACT_NOT_CONFIRMED",
                    f"Confirm at least one non-promotion selling point at "
                    f"/products/{pid_label} before running video generation.",
                )
            return bundle
        if project.fact_binding_mode is not FactBindingMode.BOUND:
            return None
        if self.fact_loader is None:
            raise StepBlocked(
                "FACT_VERIFIER_UNAVAILABLE",
                "Fact verifier is required for bound video projects.",
            )
        try:
            bundle = await self.fact_loader(project)
        except FactStateDegraded as exc:
            gate = build_degraded_fact_gate(
                product_id=exc.product_id,
                fact_snapshot_id=exc.fact_snapshot_id,
                degraded_facts=exc.degraded_facts,
            )
            raise StepBlocked(
                exc.code,
                str(exc),
                output={"fact_gate": gate},
            ) from exc
        if bundle is None:
            raise StepBlocked(
                "FACT_VERIFIER_UNAVAILABLE",
                "Bound fact snapshot could not be verified.",
            )
        return bundle

    async def execute_with_lease(
        self,
        project: VideoProject,
        step: VideoProjectStep,
        *,
        lease_token: UUID | None = None,
    ) -> dict[str, Any]:
        # Re-verify bound facts under row lock BEFORE any paid provider call,
        # submit reservation, or media assembly step.
        fact_bundle = await self._load_bound_fact_bundle(project)
        if step.key in _IMAGE_STEPS:
            if self.image_provider is None and self.image_task_provider is None:
                raise StepBlocked(
                    "IMAGE_PROVIDER_NOT_ENABLED",
                    "Configure a Tencent Cloud VOD AIGC credential in Settings.",
                )
            return await self._image(project, step, lease_token=lease_token)
        if step.key is StepKey.TTS_AUDIO:
            if self.tts_provider is None:
                raise StepBlocked(
                    "TTS_PROVIDER_NOT_CONFIGURED",
                    "Configure a Tencent Cloud MPS TTS credential in Settings.",
                )
            return await self._tts(
                project, lease_token=lease_token, fact_bundle=fact_bundle
            )
        if step.key is StepKey.ASSEMBLE_FINAL:
            await self._require_step_asset(project, step)
            return await self._assemble(project, fact_bundle=fact_bundle)
        if step.key is StepKey.SEEDANCE_CLIPS:
            return await self._video(
                project, step, lease_token=lease_token, fact_bundle=fact_bundle
            )
        return await self._text(
            project, step, lease_token=lease_token, fact_bundle=fact_bundle
        )

    async def _text(
        self,
        project: VideoProject,
        step: VideoProjectStep,
        *,
        lease_token: UUID | None = None,
        fact_bundle: FactSnapshotBundle | None = None,
    ) -> dict[str, Any]:
        asset = await self._require_step_asset(project, step)
        image_data_uris = (
            await self._analysis_image_data_uris(project, step, asset)
            if asset is not None and step.key is StepKey.VIDEO_ANALYSIS
            else ()
        )
        await ensure_paid_calls_enabled("text")
        voiceover_mode = _project_voiceover_mode(project)
        system_prompt = (
            "You are one step in an evidence-first short-video workflow. "
            "Return only JSON matching the schema. Use only the supplied brief "
            "and previous step outputs. Do not invent product claims."
        )
        if step.key in {StepKey.SCRIPTS, StepKey.REMIX_SCRIPT, StepKey.STORYBOARDS}:
            if voiceover_mode == "embedded_claim":
                system_prompt += (
                    " Use voiceover_mode='embedded_claim'. For every shot, emit "
                    "voiceover_segments whose concatenation equals voiceover: "
                    "kind='connective' allows natural spoken phrasing (questions, transitions, "
                    "scene intros, CTA) with ZERO digits/number words, ZERO unbound "
                    "efficacy/material/certification claims, and ZERO comparatives/superlatives/"
                    "scarcity; kind='claim' MUST include fact_id and copy one confirmed selling "
                    "point verbatim without paraphrasing, abbreviating, or rewriting. "
                    "Match claim length to shot duration (reserving 0.25s breath margin): "
                    "en-US <= floor(2.5*(d-0.25)) words, zh-CN <= floor(4.0*(d-0.25)) han chars; "
                    "never shorten a claim to fit. Default to per-shot TTS with no cross-shot "
                    "sentences. In storyboards, output concrete camera, action, and human/hand "
                    "framing elements (using exact field names camera and action)."
                )
            else:
                system_prompt += (
                    " Each shot's voiceover (and on_screen_text when present) MUST copy ONE "
                    "confirmed selling point verbatim character-for-character from product_claims, "
                    "without paraphrasing, abbreviating, combining multiple selling points, or "
                    "adding trailing punctuation "
                    "(卖点原文要逐字照抄，不要加句末标点；每个镜头的 voiceover 必须逐字等于一条已确认卖点，"
                    "不得改写、缩写或合并多条卖点。"
                    "正例：已确认卖点为“12小时长效保温保冷”和“整杯仅重180克轻便随行”时，"
                    "shots[0].voiceover 写“12小时长效保温保冷”；"
                    "反例：改写或合并成“纯钛双层，轻180克，保温12小时”均不合规，会被事实校验拦截)."
                )
        user_prompt = _text_prompt(
            project,
            step,
            fact_bundle=fact_bundle,
            voiceover_mode=voiceover_mode,
        )
        request = TextGenerationRequest(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            json_schema=_schema_for(
                step.key,
                fact_bound=fact_bundle is not None,
                voiceover_mode=voiceover_mode,
            ),
            max_tokens=2500,
            image_data_uris=image_data_uris,
        )
        provider_label = getattr(self.text_provider, "provider_label", "text")
        model_hint = _resolve_text_model_hint(self.text_provider)
        input_digest = canonical_digest(
            {
                "step": step.key.value,
                "system_prompt": system_prompt,
                "user_prompt": user_prompt,
                "max_tokens": request.max_tokens,
                "image_count": len(image_data_uris),
                "model": model_hint,
            }
        )
        idempotency_key = _short_idempotency_key(project.id, step.key.value, input_digest)
        est_prompt_tokens, max_output_tokens = estimate_text_tokens(
            f"{system_prompt}\n{user_prompt}",
            max_output_tokens=request.max_tokens,
        )
        reserve_text = getattr(self.journal, "reserve_text_submit", None)
        attempt_id: UUID | None = None
        if callable(reserve_text):
            try:
                reservation = await reserve_text(
                    project.id,
                    step.key.value,
                    input_digest=input_digest,
                    idempotency_key=idempotency_key,
                    provider=provider_label,
                    model=model_hint,
                    estimated_prompt_tokens=est_prompt_tokens,
                    max_output_tokens=max_output_tokens,
                    limits=self.budget_limits,
                    lease_token=lease_token,
                )
            except JournalSubmitBlocked as exc:
                raise StepBlocked(exc.code, str(exc)) from exc
            attempt_id = reservation.attempt_id

        try:
            result = await self.text_provider.generate(request)
        except TextProviderError as exc:
            outcome = getattr(exc, "submit_outcome", "unknown")
            if outcome == "not_accepted":
                if attempt_id is not None:
                    await self.journal.mark_submit_rejected(
                        attempt_id,
                        project_id=project.id,
                        step_key=step.key.value,
                        operation="text",
                        error_code=exc.code,
                        error_detail=redact_text(str(exc)),
                    )
                raise StepExecutionFailed(exc.code, str(exc)) from exc
            if outcome == "accepted":
                used_in, used_out, usage_estimated = extract_text_usage_tokens(
                    getattr(exc, "usage", None),
                    prompt_text=f"{system_prompt}\n{user_prompt}",
                    output_text="",
                )
                text_units = {
                    "prompt_tokens": used_in,
                    "completion_tokens": used_out,
                }
                effective_model = getattr(exc, "model", None) or model_hint
                finish_reason = getattr(exc, "finish_reason", None)
                reasoning_tokens = _extract_reasoning_tokens(getattr(exc, "usage", None))
                user_error_code = "STEP_OUTPUT_INVALID"
                LOGGER.error(
                    "text step output invalid after provider acceptance",
                    extra={
                        "event": "text_step_output_invalid_after_accept",
                        "project_id": str(project.id),
                        "step": step.key.value,
                        "provider": provider_label,
                        "model": effective_model,
                        "error_code": user_error_code,
                        "provider_error_code": exc.code,
                        "reason": getattr(exc, "reason", None),
                        "finish_reason": finish_reason,
                        "prompt_tokens": used_in,
                        "completion_tokens": used_out,
                        "reasoning_tokens": reasoning_tokens,
                        "usage_estimated": usage_estimated,
                    },
                )
                if attempt_id is not None:
                    await self.journal.mark_submit_accepted(attempt_id)
                cost_receipt = await self._fail_after_accept_receipt(
                    attempt_id=attempt_id,
                    error_code=user_error_code,
                    error_detail=redact_text(str(exc)),
                    settle_instead_of_release=True,
                    actual_units=text_units,
                    usage_estimated=usage_estimated,
                )
                if not cost_receipt:
                    cost_receipt = _price_card_cost_fallback(
                        operation="text",
                        model=effective_model,
                        units=text_units,
                        usage_estimated=usage_estimated,
                    )
                await self.journal.record_provider_completed(
                    project.id,
                    step.key.value,
                    {
                        "operation": "text",
                        "provider": provider_label,
                        "model": effective_model,
                        "task_id": None,
                        "units": text_units,
                        "status": "failed",
                        "error_code": user_error_code,
                        "finish_reason": finish_reason,
                        **cost_receipt,
                    },
                )
                raise StepExecutionFailed(
                    user_error_code,
                    f"{step.key.value} returned invalid or truncated output "
                    f"(finish_reason={finish_reason or 'unknown'}).",
                ) from exc
            if attempt_id is not None:
                await self.journal.mark_submit_unreconciled(
                    attempt_id,
                    error_code=exc.code,
                    error_detail=redact_text(str(exc)),
                )
            raise StepBlocked(
                "TEXT_SUBMIT_UNRECONCILED",
                "Text LLM submit outcome is unknown. Reconcile it before retrying.",
            ) from exc
        except Exception as exc:
            if attempt_id is not None:
                await self.journal.mark_submit_unreconciled(
                    attempt_id,
                    error_code="TEXT_SUBMIT_UNRECONCILED",
                    error_detail=redact_text(str(exc)),
                )
            raise

        # Provider returned 200 content: settle real token usage BEFORE output parsing / fact gate
        # so already-incurred LLM costs are never lost.
        used_in, used_out, usage_estimated = extract_text_usage_tokens(
            result.usage,
            prompt_text=f"{system_prompt}\n{user_prompt}",
            output_text=result.content,
        )
        text_units = {
            "prompt_tokens": used_in,
            "completion_tokens": used_out,
        }
        if attempt_id is not None:
            await self.journal.mark_submit_accepted(attempt_id)
        cost_receipt = await self._settle_cost_receipt(
            attempt_id=attempt_id,
            operation="text",
            model=result.model or model_hint,
            units=text_units,
            resolution=None,
            usage_estimated=usage_estimated,
        )
        await self.journal.record_provider_completed(
            project.id,
            step.key.value,
            {
                "operation": "text",
                "provider": provider_label,
                "model": result.model,
                "task_id": None,
                "units": text_units,
                "status": "succeeded",
                **cost_receipt,
            },
        )
        try:
            parsed = json.loads(result.content)
        except (json.JSONDecodeError, ValueError) as exc:
            raise StepExecutionFailed(
                "STEP_OUTPUT_INVALID",
                f"{step.key.value} returned non-JSON content.",
            ) from exc
        if not isinstance(parsed, dict):
            raise StepExecutionFailed(
                "STEP_OUTPUT_INVALID",
                f"{step.key.value} returned a non-object JSON value.",
            )
        output: dict[str, Any] = {
            "step": step.key.value,
            "model": result.model,
            "analysis_image_count": len(image_data_uris),
            "data": parsed,
        }
        if fact_bundle is not None and step.key in {
            StepKey.SCRIPTS,
            StepKey.REMIX_SCRIPT,
            StepKey.STORYBOARDS,
            StepKey.FAST_DRAFT,
        }:
            upstream_shots: list[dict[str, Any]] | None = None
            if step.key is StepKey.STORYBOARDS:
                prior_script = _prior_step_data(project, StepKey.SCRIPTS) or _prior_step_data(
                    project, StepKey.REMIX_SCRIPT
                )
                if prior_script is not None and isinstance(prior_script.get("shots"), list):
                    upstream_shots = [
                        shot for shot in prior_script["shots"] if isinstance(shot, dict)
                    ]
            gate = validate_script_step_output(
                step_key=step.key,
                data=parsed,
                bundle=fact_bundle,
                upstream_shots=upstream_shots,
                voiceover_mode=voiceover_mode,
            )
            if not gate.passed:
                detail = "; ".join(item.message for item in gate.findings[:3])
                raise StepBlocked(
                    "FACT_GATE_BLOCKED",
                    f"Fact gate blocked {step.key.value}: {detail}",
                    output={"fact_gate": gate.to_dict()},
                )
            output["fact_gate"] = gate.to_dict()
        elif (
            project.fact_binding_mode is FactBindingMode.EXEMPT
            and step.key is StepKey.FAST_DRAFT
        ):
            gate = validate_exempt_text_output(step_key=step.key, data=parsed)
            if not gate.passed:
                detail = "; ".join(item.message for item in gate.findings[:3])
                raise StepBlocked(
                    "FACT_GATE_BLOCKED",
                    f"Fact gate blocked {step.key.value}: {detail}",
                    output={"fact_gate": gate.to_dict()},
                )
            output["fact_gate"] = gate.to_dict()
        return output

    async def _settle_cost_receipt(
        self,
        *,
        attempt_id: UUID | None,
        operation: BillingOperation,
        model: str,
        units: dict[str, Any],
        resolution: str | None = None,
        usage_estimated: bool = False,
    ) -> dict[str, Any]:
        mark_succeeded = getattr(self.journal, "mark_submit_succeeded", None)
        if attempt_id is not None and callable(mark_succeeded):
            receipt = await mark_succeeded(
                attempt_id,
                actual_units=units,
                resolution=resolution,
                usage_estimated=usage_estimated,
            )
            if isinstance(receipt, dict):
                return receipt
        return _price_card_cost_fallback(
            operation=operation,
            model=model,
            units=units,
            resolution=resolution,
            usage_estimated=usage_estimated,
        )

    async def _fail_after_accept_receipt(
        self,
        *,
        attempt_id: UUID | None,
        error_code: str,
        error_detail: str,
        settle_instead_of_release: bool,
        actual_units: dict[str, Any] | None = None,
        usage_estimated: bool = False,
    ) -> dict[str, Any]:
        mark_failed = getattr(self.journal, "mark_submit_failed_after_accept", None)
        if attempt_id is not None and callable(mark_failed):
            kwargs: dict[str, Any] = {
                "error_code": error_code,
                "error_detail": error_detail,
                "settle_instead_of_release": settle_instead_of_release,
                "actual_units": actual_units,
            }
            if "usage_estimated" in inspect.signature(mark_failed).parameters:
                kwargs["usage_estimated"] = usage_estimated
            receipt = await mark_failed(attempt_id, **kwargs)
            if isinstance(receipt, dict):
                return receipt
        return {}

    async def _check_budget(
        self,
        project: VideoProject,
        *,
        images: int = 0,
        video_seconds: float = 0.0,
        tts_characters: int = 0,
        submit: bool = True,
    ) -> None:
        usage = await self.journal.usage(project.id)
        try:
            assert_budget(
                self.budget_limits,
                usage,
                images=images,
                video_seconds=video_seconds,
                tts_characters=tts_characters,
                submit=submit,
            )
        except BudgetExceeded as exc:
            raise StepBlocked(exc.code, str(exc)) from exc

    async def _require_step_asset(
        self,
        project: VideoProject,
        step: VideoProjectStep,
    ) -> VideoProjectAsset | None:
        required = scene_step_definition(project.scene, step.key).asset_kind
        if required is None:
            return None
        asset = _asset_for(project, required)
        if asset is None:
            raise StepBlocked(
                "SCENE_ASSET_REQUIRED",
                f"Upload a {required.value} asset before running {step.key.value}.",
            )
        return asset

    async def _analysis_image_data_uris(
        self,
        project: VideoProject,
        step: VideoProjectStep,
        asset: VideoProjectAsset,
    ) -> tuple[str, ...]:
        if self.frame_extractor is None:
            return ()
        source = await self._resolve_asset_path(asset, project_id=project.id)
        if source is None:
            raise StepBlocked(
                "MEDIA_ASSET_UNAVAILABLE",
                "The stored media asset is unavailable.",
            )
        frames_dir = self._project_root(project.id) / "analysis" / step.key.value
        if frames_dir.exists():
            shutil.rmtree(frames_dir)
        try:
            frames = await self.frame_extractor.extract(
                source,
                count=3,
                output_dir=frames_dir,
            )
        except MediaFrameError as exc:
            raise StepExecutionFailed(
                "VIDEO_ANALYSIS_UNAVAILABLE",
                str(exc),
            ) from exc
        data_uris: list[str] = []
        for frame in frames[:3]:
            payload = frame.read_bytes()
            if not payload or len(payload) > 2 * 1024 * 1024:
                continue
            encoded = base64.b64encode(payload).decode("ascii")
            data_uris.append(f"data:image/jpeg;base64,{encoded}")
        return tuple(data_uris)

    async def _resolve_motion_reference(
        self,
        project: VideoProject,
    ) -> tuple[str | None, str | None]:
        """Resolve a motion reference to (short_lived_url, stable_digest_anchor).

        DEC-M2-02 / ACC-001:
        1. Prefer ``brief.motion_reference_object_key`` and JIT presign <= 900s.
        2. For legacy ``brief.motion_video_url``: if it parses to a COS key owned
           by the active tenant, convert to JIT presign <= 900s; cross-tenant COS
           keys fail closed; otherwise validate as a public HTTPS URL via SsrfGuard.
        """
        raw_object_key = project.brief.get("motion_reference_object_key")
        if isinstance(raw_object_key, str) and raw_object_key.strip():
            key = raw_object_key.strip()
            if (
                key.lower().startswith(("http://", "https://"))
                or "?" in key
                or "\\" in key
                or ".." in key.split("/")
            ):
                raise StepBlocked(
                    "MOTION_REFERENCE_INVALID",
                    "brief.motion_reference_object_key must be a valid object key.",
                )
            ttl = self.motion_reference_presign_ttl_seconds
            parsed = parse_tenant_motion_reference_key(key)
            if parsed is not None:
                owner_tenant_id, _filename = parsed
                active_tenant_id = self._effective_tenant_id()
                if active_tenant_id is not None and owner_tenant_id != active_tenant_id:
                    raise StepBlocked(
                        "MOTION_REFERENCE_INVALID",
                        "Motion reference object key does not belong to the active tenant.",
                    )
                signed = (
                    self.object_store.presign_get(key, ttl_seconds=ttl)
                    if self.object_store is not None
                    else None
                )
            else:
                scope: str | None = None
                if self.motion_preset_scope_loader is not None:
                    scope = await self.motion_preset_scope_loader(key)
                if scope is None:
                    raise StepBlocked(
                        "MOTION_REFERENCE_INVALID",
                        "Motion reference object key is not registered for this tenant.",
                    )
                presign_raw = getattr(self.object_store, "presign_raw_key", None)
                if scope == "raw" and callable(presign_raw):
                    signed = presign_raw(key, ttl_seconds=ttl)
                elif self.object_store is not None:
                    signed = self.object_store.presign_get(key, ttl_seconds=ttl)
                else:
                    signed = None
            if not signed:
                raise StepBlocked(
                    "MOTION_REFERENCE_STORE_UNAVAILABLE",
                    "Object storage is unavailable for JIT motion reference signing.",
                )
            try:
                validated = await validate_motion_video_url(signed, self.ssrf_guard)
            except SourceFetchBlocked as exc:
                raise StepBlocked(
                    "MOTION_URL_INVALID",
                    "Signed motion reference URL failed public URL validation.",
                ) from exc
            return validated, f"object_key:{key}"

        legacy_url = _motion_video_url(project)
        if legacy_url is None:
            reused_assets = project.brief.get("reused_assets")
            if isinstance(reused_assets, list):
                for entry in reused_assets:
                    if not isinstance(entry, dict) or entry.get("role") != "motion_reference":
                        continue
                    raw_asset_id = entry.get("asset_id")
                    raw_source_project_id = entry.get("source_project_id")
                    raw_object_key = entry.get("object_key")
                    if not (
                        isinstance(raw_asset_id, str)
                        and isinstance(raw_source_project_id, str)
                        and isinstance(raw_object_key, str)
                    ):
                        continue
                    try:
                        asset_uuid = UUID(raw_asset_id)
                        source_project_uuid = UUID(raw_source_project_id)
                    except ValueError as exc:
                        raise StepBlocked(
                            "MEDIA_ASSET_NOT_FOUND",
                            "Reused motion asset reference is invalid.",
                        ) from exc
                    if self.reused_asset_validator is not None:
                        ok, block_code = await self.reused_asset_validator(
                            asset_uuid, "motion_reference"
                        )
                        if not ok:
                            raise StepBlocked(
                                block_code or "MEDIA_ASSET_RIGHTS_BLOCKED",
                                "Reused motion asset is no longer eligible for execution.",
                            )
                    active_tenant_id = self._effective_tenant_id()
                    if active_tenant_id is not None:
                        safe_rel = validate_project_storage_path(
                            raw_object_key,
                            tenant_id=active_tenant_id,
                            project_id=source_project_uuid,
                        )
                        if safe_rel is None:
                            raise StepBlocked(
                                "MEDIA_ASSET_NOT_FOUND",
                                "Reused motion asset does not belong to the active tenant.",
                            )
                    else:
                        safe_rel = raw_object_key
                    if self.object_store is None:
                        raise StepBlocked(
                            "MOTION_REFERENCE_STORE_UNAVAILABLE",
                            "Object storage is unavailable for JIT reused asset signing.",
                        )
                    signed = self.object_store.presign_get(
                        safe_rel,
                        ttl_seconds=self.motion_reference_presign_ttl_seconds,
                    )
                    if not signed:
                        raise StepBlocked(
                            "MOTION_REFERENCE_STORE_UNAVAILABLE",
                            "Object storage is unavailable for JIT reused asset signing.",
                        )
                    try:
                        validated = await validate_motion_video_url(signed, self.ssrf_guard)
                    except SourceFetchBlocked as exc:
                        raise StepBlocked(
                            "MOTION_URL_INVALID",
                            "Signed reused motion asset URL failed public URL validation.",
                        ) from exc
                    sha_anchor = str(entry.get("sha256") or "")
                    return validated, f"reused_asset:{asset_uuid}:{sha_anchor}"
            return None, None
        cos_host = getattr(self.object_store, "cos_host", None)
        if isinstance(cos_host, str) and cos_host and self.object_store is not None:
            cos_prefix = str(getattr(self.object_store, "cos_prefix", ""))
            legacy_prefixes = tuple(getattr(self.object_store, "legacy_read_prefixes", ()))
            extracted = extract_motion_key_from_cos_url(
                legacy_url,
                cos_host=cos_host,
                prefixes=(cos_prefix, *legacy_prefixes),
            )
            if extracted is not None:
                owner_tenant_id, rel_key, raw_key, matched_legacy = extracted
                active_tenant_id = self._effective_tenant_id()
                if active_tenant_id is not None and owner_tenant_id != active_tenant_id:
                    raise StepBlocked(
                        "MOTION_REFERENCE_INVALID",
                        "Motion reference URL does not belong to the active tenant.",
                    )
                ttl = self.motion_reference_presign_ttl_seconds
                presign_raw = getattr(self.object_store, "presign_raw_key", None)
                if matched_legacy and callable(presign_raw):
                    resigned = presign_raw(raw_key, ttl_seconds=ttl)
                else:
                    resigned = self.object_store.presign_get(rel_key, ttl_seconds=ttl)
                if not resigned:
                    raise StepBlocked(
                        "MOTION_REFERENCE_STORE_UNAVAILABLE",
                        "Object storage is unavailable for JIT motion reference signing.",
                    )
                try:
                    validated = await validate_motion_video_url(resigned, self.ssrf_guard)
                except SourceFetchBlocked as exc:
                    raise StepBlocked(
                        "MOTION_URL_INVALID",
                        "Signed motion reference URL failed public URL validation.",
                    ) from exc
                return validated, f"object_key:{rel_key}"
        try:
            validated = await validate_motion_video_url(legacy_url, self.ssrf_guard)
        except SourceFetchBlocked as exc:
            raise StepBlocked(
                "MOTION_URL_INVALID",
                "brief.motion_video_url must be a public https URL.",
            ) from exc
        return validated, legacy_url

    async def _source_video_first_frame_data_uri(
        self,
        project: VideoProject,
    ) -> str | None:
        if self.frame_extractor is None:
            return None
        asset = _asset_for(project, AssetKind.SOURCE_VIDEO)
        if asset is None:
            return None
        source = await self._resolve_asset_path(asset, project_id=project.id)
        if source is None:
            return None
        frames_dir = self._project_root(project.id) / "motion" / "first-frame"
        if frames_dir.exists():
            shutil.rmtree(frames_dir)
        try:
            frames = await self.frame_extractor.extract(
                source,
                count=1,
                output_dir=frames_dir,
            )
        except MediaFrameError as exc:
            raise StepExecutionFailed(
                "MOTION_FIRST_FRAME_UNAVAILABLE",
                str(exc),
            ) from exc
        if not frames:
            return None
        payload = frames[0].read_bytes()
        if not payload or len(payload) > 10 * 1024 * 1024:
            return None
        mime_type = _sniff_image_mime(payload)
        encoded = base64.b64encode(payload).decode("ascii")
        return f"data:{mime_type};base64,{encoded}"

    async def _video(
        self,
        project: VideoProject,
        step: VideoProjectStep,
        *,
        lease_token: UUID | None = None,
        fact_bundle: FactSnapshotBundle | None = None,
    ) -> dict[str, Any]:
        route = video_route(project.scene)
        spec = video_model(route.primary)
        motion_video_url: str | None = None
        motion_reference_digest: str | None = None
        if spec.motion_control:
            motion_video_url, motion_reference_digest = await self._resolve_motion_reference(
                project
            )
        first_frame_url = await self._resolve_first_image_data_uri(project)
        if spec.motion_control:
            if motion_video_url is None:
                raise StepBlocked(
                    "MOTION_INPUT_REQUIRED",
                    "Set brief.motion_reference_object_key or brief.motion_video_url.",
                )
            if first_frame_url is None:
                first_frame_url = await self._source_video_first_frame_data_uri(project)
            if first_frame_url is None:
                raise StepBlocked(
                    "MOTION_FIRST_FRAME_REQUIRED",
                    "Upload a source_video asset or provide a keyframe image for motion control.",
                )
        duration, resolution, aspect_ratio = _video_defaults(project, spec.model_id)
        raw_prompt = _video_prompt(project)
        subject_spec: ProductSubjectSpec | None = None
        if fact_bundle is not None:
            subject_spec = build_product_subject_spec(
                snapshot=fact_bundle.snapshot,
                selected_facts=list(fact_bundle.selected_facts.values()),
                excluded_facts=fact_bundle.excluded_facts,
                brief=project.brief,
                is_bound=True,
            )
        elif project.fact_binding_mode is FactBindingMode.BOUND:
            subject_spec = build_product_subject_spec(
                snapshot=None,
                brief=project.brief,
                is_bound=True,
            )
        required_product_name = subject_spec.product_name if subject_spec is not None else None
        product_primary_image_url = subject_spec.primary_image_url if subject_spec is not None else None
        appearance_lock = (
            resolve_locked_appearance_text(subject_spec, brief=project.brief)
            if subject_spec is not None
            else None
        )
        execution_class = parse_shot_execution_class(project.brief.get("shot_execution_class"))
        has_explicit_first_frame = bool(first_frame_url and first_frame_url.strip())
        seamless_extension = (
            True
            if has_explicit_first_frame
            else (
                subject_spec.primary_image_seamless_extension
                if subject_spec is not None
                else False
            )
        )
        consistency = resolve_shot_video_request(
            model=spec.model_id,
            duration_seconds=duration,
            resolution=resolution,
            aspect_ratio=aspect_ratio,
            first_frame_url=first_frame_url,
            product_primary_image_url=product_primary_image_url,
            motion_video_url=motion_video_url,
            audio=False,
            execution_class=execution_class,
            seamless_extension=seamless_extension,
        )
        sensitive_category = (
            str(project.brief.get("sensitive_category")).strip()
            if isinstance(project.brief.get("sensitive_category"), str)
            else None
        )
        scene_lighting = (
            str(project.brief.get("scene_lighting_bible")).strip()
            if isinstance(project.brief.get("scene_lighting_bible"), str)
            else ""
        )
        has_compiler_context = bool(
            execution_class is not None
            or sensitive_category
            or scene_lighting
            or project.brief.get("camera")
            or project.brief.get("action")
        )
        if has_compiler_context:
            compiled = compile_video_prompt(
                PromptCompileInput(
                    model_id=spec.model_id,
                    execution_class=execution_class,
                    input_mode=consistency.mode,
                    visual_description=raw_prompt,
                    action=str(project.brief.get("action") or ""),
                    camera=str(project.brief.get("camera") or ""),
                    appearance_lock=appearance_lock,
                    product_name=required_product_name,
                    shared_scene_lighting=scene_lighting,
                    sensitive_category=sensitive_category,
                    aspect_ratio=aspect_ratio,
                    reference_image_count=len(consistency.reference_image_urls),
                )
            )
            prompt = compiled.prompt
        elif subject_spec is not None and appearance_lock is not None:
            prompt = compose_bound_video_prompt(
                base_prompt=raw_prompt,
                appearance_lock=appearance_lock,
                product_name=subject_spec.product_name,
                max_length=resolve_model_prompt_max_length(spec.model_id),
            )
        else:
            prompt = raw_prompt
        fallback_reason = consistency.fallback_reason or (
            subject_spec.image_unavailable_reason if subject_spec is not None else None
        )
        digest_payload = {
            "model": spec.model_id,
            "prompt": prompt,
            "duration_seconds": duration,
            "resolution": resolution,
            "aspect_ratio": aspect_ratio,
            "has_first_frame": consistency.first_frame_url is not None,
            "reference_image_urls": list(consistency.reference_image_urls),
            "consistency_mode": consistency.mode,
            # Anchor idempotency on stable object_key rather than volatile JIT URLs (DEC-M2-02).
            "motion_reference": motion_reference_digest,
        }
        input_digest = canonical_digest(digest_payload)
        idempotency_key = _short_idempotency_key(project.id, StepKey.SEEDANCE_CLIPS.value, input_digest)
        request = VideoGenerationRequest(
            model=spec.model_id,
            prompt=prompt,
            duration_seconds=duration,
            resolution=resolution,
            aspect_ratio=aspect_ratio,
            audio=consistency.audio,
            seed=consistency.seed,
            first_frame_url=consistency.first_frame_url,
            last_frame_url=consistency.last_frame_url,
            reference_image_urls=list(consistency.reference_image_urls),
            motion_video_url=motion_video_url,
            idempotency_key=idempotency_key,
            required_product_name=required_product_name,
        )
        clips_dir = self._project_root(project.id) / "clips"
        service = VideoPollService(
            self.video_provider,
            self.intake,
            self.probe,
            poll_interval_seconds=self.poll_interval_seconds,
            max_polls=self.max_polls,
        )
        provider_label = getattr(self.video_provider, "provider_label", "tokenhub")
        try:
            reservation = await self.journal.reserve_video_submit(
                project.id,
                step.key.value,
                input_digest=input_digest,
                idempotency_key=idempotency_key,
                provider=provider_label,
                model=spec.model_id,
                duration_seconds=float(duration),
                limits=self.budget_limits,
                lease_token=lease_token,
                resolution=resolution,
            )
        except TypeError:
            reservation = await self.journal.reserve_video_submit(
                project.id,
                step.key.value,
                input_digest=input_digest,
                idempotency_key=idempotency_key,
                provider=provider_label,
                model=spec.model_id,
                duration_seconds=float(duration),
                limits=self.budget_limits,
                lease_token=lease_token,
            )
        except JournalSubmitBlocked as exc:
            raise StepBlocked(exc.code, str(exc)) from exc
        video_attempt_id: UUID | None = reservation.attempt_id
        if reservation.kind == "resume":
            assert reservation.submission is not None
            submission = reservation.submission
        else:
            attempt_id = reservation.attempt_id
            try:
                await ensure_paid_calls_enabled("video")
            except StepBlocked as exc:
                if attempt_id is not None:
                    await self.journal.mark_submit_rejected(
                        attempt_id,
                        project_id=project.id,
                        step_key=step.key.value,
                        operation="video",
                        error_code=exc.code,
                        error_detail=redact_text(str(exc)),
                    )
                raise
            try:
                submission = await service.submit(request)
            except VideoProviderError as exc:
                if exc.submit_outcome == "not_accepted":
                    if attempt_id is not None:
                        await self.journal.mark_submit_rejected(
                            attempt_id,
                            project_id=project.id,
                            step_key=step.key.value,
                            operation="video",
                            error_code=exc.code,
                            error_detail=redact_text(str(exc)),
                        )
                    raise StepExecutionFailed(exc.code, str(exc)) from exc
                if attempt_id is not None:
                    await self.journal.mark_submit_unreconciled(
                        attempt_id,
                        error_code=exc.code,
                        error_detail=redact_text(str(exc)),
                    )
                raise StepBlocked(
                    "VIDEO_SUBMIT_UNRECONCILED",
                    "Video submit outcome is unknown. Reconcile the provider task before retrying.",
                ) from exc
            except Exception as exc:
                if attempt_id is not None:
                    await self.journal.mark_submit_unreconciled(
                        attempt_id,
                        error_code="VIDEO_SUBMIT_UNRECONCILED",
                        error_detail=redact_text(str(exc)),
                    )
                raise
            if attempt_id is not None:
                await self.journal.mark_submit_accepted(
                    attempt_id,
                    external_task_id=submission.task_id,
                )
            await self.journal.record_submitted(project.id, step.key.value, submission)
        try:
            if self.requeue_on_poll_pending:
                count_deferrals = getattr(self.journal, "count_poll_deferrals", None)
                prior_polls = (
                    await count_deferrals(
                        project.id, step.key.value, "video", submission.task_id
                    )
                    if callable(count_deferrals)
                    else 0
                )
                remaining = max(1, self.max_polls - prior_polls)
                batch = min(self.max_polls_per_invocation, remaining)
                polled_result = None
                for offset in range(1, batch + 1):
                    polled_result = await service.poll_once(submission, clips_dir)
                    if polled_result is not None:
                        break
                    total_polls = prior_polls + offset
                    if total_polls >= self.max_polls:
                        raise VideoPollTimeout(
                            f"Video task {submission.task_id} did not finish "
                            f"within {self.max_polls} polls."
                        )
                    if offset == batch:
                        raise StepPollPending(
                            step_key=step.key.value,
                            operation="video",
                            task_id=submission.task_id,
                            poll_count=total_polls,
                            next_delay_seconds=self.poll_interval_seconds,
                        )
                    await service.sleep(self.poll_interval_seconds)
                if polled_result is None:
                    raise VideoPollTimeout(
                        f"Video task {submission.task_id} did not finish "
                        f"within {self.max_polls} polls."
                    )
                result = polled_result
            else:
                result = await service.complete(submission, clips_dir)
        except VideoProviderError as exc:
            raise StepExecutionFailed(exc.code, str(exc)) from exc
        except MediaIntakeError as exc:
            raise StepExecutionFailed(exc.code, str(exc)) from exc
        except MediaProbeError as exc:
            raise StepExecutionFailed(exc.code, str(exc)) from exc
        except VideoPollTimeout as exc:
            raise StepExecutionFailed(exc.code, str(exc)) from exc
        except VideoPollFailed as exc:
            # Post-acceptance terminal failure: release credits ONLY, never refund paid_submits.
            fail_receipt = await self._fail_after_accept_receipt(
                attempt_id=video_attempt_id,
                error_code=exc.code,
                error_detail=redact_text(str(exc)),
                settle_instead_of_release=False,
            )
            await self.journal.record_provider_completed(
                project.id,
                step.key.value,
                {
                    "operation": "video",
                    "provider": submission.provider,
                    "model": submission.model,
                    "task_id": submission.task_id,
                    "units": {},
                    "status": "failed",
                    "error_code": exc.code,
                    **fail_receipt,
                },
            )
            raise StepExecutionFailed(exc.code, str(exc)) from exc
        stable_path = clips_dir / f"{StepKey.SEEDANCE_CLIPS.value}.mp4"
        shutil.copyfile(result.artifact.path, stable_path)
        clip_storage_path = str(stable_path.relative_to(self.output_root))
        storage_sync = await self._sync_to_object_store(
            clip_storage_path,
            stable_path,
            content_type="video/mp4",
            project_id=project.id,
            step_key=step.key.value,
        )
        video_units = {"seconds": result.artifact.duration_seconds}
        cost_receipt = await self._settle_cost_receipt(
            attempt_id=video_attempt_id,
            operation="video",
            model=result.submission.model,
            units=video_units,
            resolution=resolution,
        )
        await self.journal.record_provider_completed(
            project.id,
            step.key.value,
            {
                "operation": "video",
                "provider": result.submission.provider,
                "model": result.submission.model,
                "task_id": result.submission.task_id,
                "units": video_units,
                "storage_path": clip_storage_path,
                "sha256": result.artifact.sha256,
                "storage_sync": storage_sync,
                "consistency_mode": consistency.mode,
                "degraded_fields": list(consistency.degraded_fields),
                "reference_image_count": len(consistency.reference_image_urls),
                "fallback_reason": fallback_reason,
                "reference_image_fallback_reason": fallback_reason,
                "status": "succeeded",
                **cost_receipt,
            },
        )
        return {
            "step": StepKey.SEEDANCE_CLIPS.value,
            "provider": result.submission.provider,
            "model": result.submission.model,
            "data": {
                "prompt": prompt,
                "storage_path": clip_storage_path,
                "sha256": result.artifact.sha256,
                "size_bytes": stable_path.stat().st_size,
                "duration_seconds": result.artifact.duration_seconds,
                "width": result.artifact.width,
                "height": result.artifact.height,
                "has_audio": result.artifact.has_audio,
                "storage_sync": storage_sync,
                "consistency_mode": consistency.mode,
                "degraded_fields": list(consistency.degraded_fields),
                "reference_image_count": len(consistency.reference_image_urls),
                "fallback_reason": fallback_reason,
                "reference_image_fallback_reason": fallback_reason,
            },
        }

    async def _image(
        self,
        project: VideoProject,
        step: VideoProjectStep,
        *,
        lease_token: UUID | None = None,
    ) -> dict[str, Any]:
        assert self.image_provider is not None or self.image_task_provider is not None
        prompt = _image_prompt(project, step)
        if not prompt:
            raise StepBlocked(
                "IMAGE_PROMPT_MISSING",
                "No storyboard, prompt or product description is available for images.",
            )
        try:
            count = int(project.brief.get("image_count") or 1)
        except (TypeError, ValueError) as exc:
            raise StepExecutionFailed(
                "IMAGE_INPUT_INVALID",
                "image_count must be an integer.",
            ) from exc
        if not 1 <= count <= 4:
            raise StepExecutionFailed(
                "IMAGE_INPUT_INVALID",
                "image_count must be between 1 and 4.",
            )
        model = str(project.brief.get("image_model") or self.image_model).strip()
        size = _image_size(project)
        seed = _optional_int(project.brief.get("image_seed"))
        reference_images = _reference_images(project)
        base_request = ImageGenerationRequest(
            model=model,
            prompt=prompt,
            size=size,
            n=count,
            response_format="url",
            seed=seed,
            reference_images=reference_images,
        )
        canonical_payload = base_request.model_dump(mode="json")
        canonical_payload.pop("idempotency_key", None)
        input_digest = canonical_digest(canonical_payload)
        request = base_request.model_copy(
            update={
                "idempotency_key": _short_idempotency_key(
                    project.id, step.key.value, input_digest
                )
            }
        )
        submission: ImageSubmission | None = None
        resumed = False
        image_attempt_id: UUID | None = None
        if self.image_task_provider is not None:
            result, submission, resumed, image_attempt_id = await self._image_task(
                project,
                step,
                request,
                input_digest=input_digest,
                lease_token=lease_token,
            )
        else:
            assert self.image_provider is not None
            await ensure_paid_calls_enabled("image")
            sync_provider_label = getattr(self.image_provider, "provider_label", "image")
            idempotency_key = request.idempotency_key or _short_idempotency_key(
                project.id, step.key.value, input_digest
            )
            try:
                reservation = await self.journal.reserve_image_submit(
                    project.id,
                    step.key.value,
                    input_digest=input_digest,
                    idempotency_key=idempotency_key,
                    provider=sync_provider_label,
                    model=request.model,
                    image_count=count,
                    limits=self.budget_limits,
                    lease_token=lease_token,
                    resolution=normalize_image_resolution(size),
                )
            except TypeError:
                reservation = await self.journal.reserve_image_submit(
                    project.id,
                    step.key.value,
                    input_digest=input_digest,
                    idempotency_key=idempotency_key,
                    provider=sync_provider_label,
                    model=request.model,
                    image_count=count,
                    limits=self.budget_limits,
                    lease_token=lease_token,
                )
            except JournalSubmitBlocked as exc:
                raise StepBlocked(exc.code, str(exc)) from exc
            image_attempt_id = reservation.attempt_id
            try:
                result = await self.image_provider.generate(request)
            except ImageProviderError as exc:
                if exc.submit_outcome == "not_accepted":
                    if image_attempt_id is not None:
                        await self.journal.mark_submit_rejected(
                            image_attempt_id,
                            project_id=project.id,
                            step_key=step.key.value,
                            operation="image",
                            error_code=exc.code,
                            error_detail=redact_text(str(exc)),
                        )
                    raise StepExecutionFailed(exc.code, str(exc)) from exc
                if image_attempt_id is not None:
                    await self.journal.mark_submit_unreconciled(
                        image_attempt_id,
                        error_code=exc.code,
                        error_detail=redact_text(str(exc)),
                    )
                raise StepBlocked(
                    "IMAGE_SUBMIT_UNRECONCILED",
                    "Image submit outcome is unknown. Reconcile the provider task before retrying.",
                ) from exc
            except Exception as exc:
                if image_attempt_id is not None:
                    await self.journal.mark_submit_unreconciled(
                        image_attempt_id,
                        error_code="IMAGE_SUBMIT_UNRECONCILED",
                        error_detail=redact_text(str(exc)),
                    )
                raise
            if image_attempt_id is not None:
                await self.journal.mark_submit_accepted(
                    image_attempt_id,
                    external_task_id=result.provider_task_id,
                )
        images = await self._persist_images(project, step, result)
        storage_sync = _aggregate_storage_sync([image["storage_sync"] for image in images])
        provider_label = (
            submission.provider
            if submission is not None
            else getattr(self.image_provider, "provider_label", "image")
        )
        image_units = {"images": len(images)} if not resumed else {}
        cost_receipt = await self._settle_cost_receipt(
            attempt_id=image_attempt_id if not resumed else None,
            operation="image",
            model=result.model,
            units=image_units,
            resolution=normalize_image_resolution(size),
        )
        await self.journal.record_provider_completed(
            project.id,
            step.key.value,
            {
                "operation": "image",
                "provider": provider_label,
                "model": result.model,
                "task_id": (
                    submission.task_id if submission is not None else result.provider_task_id
                ),
                "units": image_units,
                "resumed": resumed,
                "storage_paths": [image["storage_path"] for image in images],
                "storage_sync": storage_sync,
                "status": "succeeded",
                **cost_receipt,
            },
        )
        return {
            "step": step.key.value,
            "provider": provider_label,
            "model": result.model,
            "data": {
                "prompt": prompt,
                "size": size,
                "images": images,
                "storage_sync": storage_sync,
            },
        }

    async def _image_task(
        self,
        project: VideoProject,
        step: VideoProjectStep,
        request: ImageGenerationRequest,
        *,
        input_digest: str,
        lease_token: UUID | None = None,
    ) -> tuple[ImageGenerationResult, ImageSubmission, bool, UUID | None]:
        assert self.image_task_provider is not None
        provider_label = getattr(
            self.image_task_provider,
            "provider_label",
            "image",
        )
        idempotency_key = request.idempotency_key or _short_idempotency_key(
            project.id, step.key.value, input_digest
        )
        try:
            reservation = await self.journal.reserve_image_submit(
                project.id,
                step.key.value,
                input_digest=input_digest,
                idempotency_key=idempotency_key,
                provider=provider_label,
                model=request.model,
                image_count=request.n,
                limits=self.budget_limits,
                lease_token=lease_token,
                resolution=normalize_image_resolution(request.size),
            )
        except TypeError:
            reservation = await self.journal.reserve_image_submit(
                project.id,
                step.key.value,
                input_digest=input_digest,
                idempotency_key=idempotency_key,
                provider=provider_label,
                model=request.model,
                image_count=request.n,
                limits=self.budget_limits,
                lease_token=lease_token,
            )
        except JournalSubmitBlocked as exc:
            raise StepBlocked(exc.code, str(exc)) from exc
        resumed = reservation.kind == "resume"
        attempt_id: UUID | None = reservation.attempt_id
        if resumed:
            assert reservation.submission is not None
            submission = reservation.submission
        else:
            try:
                await ensure_paid_calls_enabled("image")
            except StepBlocked as exc:
                if attempt_id is not None:
                    await self.journal.mark_submit_rejected(
                        attempt_id,
                        project_id=project.id,
                        step_key=step.key.value,
                        operation="image",
                        error_code=exc.code,
                        error_detail=redact_text(str(exc)),
                    )
                raise
            try:
                submission = await self.image_task_provider.submit(request)
            except ImageProviderError as exc:
                if exc.submit_outcome == "not_accepted":
                    if attempt_id is not None:
                        await self.journal.mark_submit_rejected(
                            attempt_id,
                            project_id=project.id,
                            step_key=step.key.value,
                            operation="image",
                            error_code=exc.code,
                            error_detail=redact_text(str(exc)),
                        )
                    raise StepExecutionFailed(exc.code, str(exc)) from exc
                if attempt_id is not None:
                    await self.journal.mark_submit_unreconciled(
                        attempt_id,
                        error_code=exc.code,
                        error_detail=redact_text(str(exc)),
                    )
                raise StepBlocked(
                    "IMAGE_SUBMIT_UNRECONCILED",
                    "Image submit outcome is unknown. Reconcile the provider task before retrying.",
                ) from exc
            except Exception as exc:
                if attempt_id is not None:
                    await self.journal.mark_submit_unreconciled(
                        attempt_id,
                        error_code="IMAGE_SUBMIT_UNRECONCILED",
                        error_detail=redact_text(str(exc)),
                    )
                raise
            if attempt_id is not None:
                await self.journal.mark_submit_accepted(
                    attempt_id,
                    external_task_id=submission.task_id,
                )
            await self.journal.record_image_submitted(
                project.id,
                step.key.value,
                submission,
                input_digest=input_digest,
                units={"images": request.n},
            )
        try:
            poll_once = getattr(self.image_task_provider, "poll_once", None)
            if self.requeue_on_poll_pending and callable(poll_once):
                count_deferrals = getattr(self.journal, "count_poll_deferrals", None)
                prior_polls = (
                    await count_deferrals(
                        project.id, step.key.value, "image", submission.task_id
                    )
                    if callable(count_deferrals)
                    else 0
                )
                remaining = max(1, self.image_max_polls - prior_polls)
                batch = min(self.max_polls_per_invocation, remaining)
                polled_image = None
                for offset in range(1, batch + 1):
                    polled_image = await poll_once(submission, request)
                    if polled_image is not None:
                        break
                    total_polls = prior_polls + offset
                    if total_polls >= self.image_max_polls:
                        raise ImageProviderError(
                            f"Image task {submission.task_id} did not finish "
                            f"within {self.image_max_polls} polls."
                        )
                    if offset == batch:
                        raise StepPollPending(
                            step_key=step.key.value,
                            operation="image",
                            task_id=submission.task_id,
                            poll_count=total_polls,
                            next_delay_seconds=self.image_poll_interval_seconds,
                        )
                if polled_image is None:
                    raise ImageProviderError(
                        f"Image task {submission.task_id} did not finish "
                        f"within {self.image_max_polls} polls."
                    )
                result = polled_image
            else:
                result = await self.image_task_provider.complete(
                    submission,
                    request,
                )
        except ImageProviderError as exc:
            # Post-acceptance terminal failure: release credits only (never refund paid_submits)
            # and keep output unit usage at 0 via status="failed".
            fail_receipt = await self._fail_after_accept_receipt(
                attempt_id=attempt_id if not resumed else None,
                error_code=exc.code,
                error_detail=redact_text(str(exc)),
                settle_instead_of_release=False,
            )
            await self.journal.record_provider_completed(
                project.id,
                step.key.value,
                {
                    "operation": "image",
                    "provider": submission.provider,
                    "model": submission.model,
                    "task_id": submission.task_id,
                    "units": {} if resumed else {"images": request.n},
                    "resumed": resumed,
                    "status": "failed",
                    "error_code": exc.code,
                    **fail_receipt,
                },
            )
            raise StepExecutionFailed(exc.code, str(exc)) from exc
        return result, submission, resumed, attempt_id

    async def _persist_images(
        self,
        project: VideoProject,
        step: VideoProjectStep,
        result: ImageGenerationResult,
    ) -> list[dict[str, Any]]:
        images_dir = self._project_root(project.id) / "images"
        images_dir.mkdir(parents=True, exist_ok=True)
        images: list[dict[str, Any]] = []
        for index, item in enumerate(result.images):
            if item.b64_json:
                try:
                    data = base64.b64decode(item.b64_json, validate=True)
                except (binascii.Error, ValueError, TypeError) as exc:
                    raise StepExecutionFailed(
                        "IMAGE_OUTPUT_INVALID",
                        "The image provider returned invalid base64 data.",
                    ) from exc
                mime_type = _sniff_image_mime(data)
                stable_path = images_dir / (f"{step.key.value}-{index}{_image_suffix(mime_type)}")
                stable_path.write_bytes(data)
                sha256 = hashlib.sha256(data).hexdigest()
                size_bytes = len(data)
            elif item.url:
                try:
                    downloaded = await self.intake.download(
                        item.url,
                        images_dir,
                    )
                except MediaIntakeError as exc:
                    raise StepExecutionFailed(exc.code, str(exc)) from exc
                mime_type = downloaded.mime_type
                if not mime_type.startswith("image/"):
                    mime_type = _sniff_image_mime(downloaded.path.read_bytes()[:16])
                stable_path = images_dir / (f"{step.key.value}-{index}{_image_suffix(mime_type)}")
                downloaded.path.replace(stable_path)
                sha256 = downloaded.sha256
                size_bytes = downloaded.size_bytes
            else:
                continue
            image_storage_path = str(stable_path.relative_to(self.output_root))
            storage_sync = await self._sync_to_object_store(
                image_storage_path,
                stable_path,
                content_type=mime_type,
                project_id=project.id,
                step_key=step.key.value,
            )
            images.append(
                {
                    "storage_path": image_storage_path,
                    "sha256": sha256,
                    "size_bytes": size_bytes,
                    "mime_type": mime_type,
                    "storage_sync": storage_sync,
                }
            )
        if not images:
            raise StepExecutionFailed(
                "IMAGE_OUTPUT_INVALID",
                "The image provider returned no usable image.",
            )
        return images

    def _resolve_tts_provider_for_project(self, project: VideoProject) -> TtsProvider | None:
        from app.domain.video.locales import normalize_locale_bcp47

        raw_lang = str(project.brief.get("language") or "zh-CN") if isinstance(project.brief, dict) else "zh-CN"
        if normalize_locale_bcp47(raw_lang).startswith("en"):
            if self.english_tts_provider is not None:
                return self.english_tts_provider
            from app.adapters.providers.tencent_cloud_tts import FakeEnglishTtsProvider

            return FakeEnglishTtsProvider()
        return self.tts_provider

    async def _tts(
        self,
        project: VideoProject,
        *,
        lease_token: UUID | None = None,
        fact_bundle: FactSnapshotBundle | None = None,
    ) -> dict[str, Any]:
        from app.domain.video.locales import normalize_locale_bcp47

        active_tts = self._resolve_tts_provider_for_project(project)
        assert active_tts is not None
        raw_lang = str(project.brief.get("language") or "zh-CN") if isinstance(project.brief, dict) else "zh-CN"
        norm_lang = normalize_locale_bcp47(raw_lang)
        is_en = norm_lang.startswith("en")
        eff_default_voice = self.default_english_voice_id if is_en else self.default_voice_id
        eff_voice_for_model = _voice_id(project) or eff_default_voice.strip()
        model_for_voice_fn = getattr(active_tts, "model_for_voice", None)
        eff_tts_model = (
            (
                model_for_voice_fn(eff_voice_for_model)
                if callable(model_for_voice_fn)
                else getattr(active_tts, "default_model", "tencent-tts-llm-v1")
            )
            if is_en
            else self.tts_model
        )
        tts_request = _build_tts_request(
            project,
            tts_model=eff_tts_model,
            default_voice_id=eff_default_voice,
            language=norm_lang,
        )
        text = tts_request.text
        tts_fact_gate_dict: dict[str, Any] | None = None
        if fact_bundle is not None:
            upstream_claims = _prior_script_fact_claims(project)
            tts_gate = validate_voiceover_for_tts(
                voiceover_text=text,
                upstream_claims=upstream_claims,
                bundle=fact_bundle,
            )
            if not tts_gate.passed:
                detail = "; ".join(item.message for item in tts_gate.findings[:3])
                raise StepBlocked(
                    "FACT_GATE_BLOCKED",
                    f"Fact gate blocked tts_audio: {detail}",
                    output={"fact_gate": tts_gate.to_dict()},
                )
            tts_fact_gate_dict = tts_gate.to_dict()
        voice_id = tts_request.voice
        response_format = tts_request.response_format
        input_digest = canonical_digest(tts_request.model_dump(mode="json"))
        idempotency_key = _short_idempotency_key(project.id, StepKey.TTS_AUDIO.value, input_digest)
        provider_label = getattr(active_tts, "provider_label", "tts")
        tts_provider_mode = "fake" if bool(getattr(active_tts, "is_fake", False)) else "live"
        try:
            reservation = await self.journal.reserve_tts_submit(
                project.id,
                StepKey.TTS_AUDIO.value,
                input_digest=input_digest,
                idempotency_key=idempotency_key,
                provider=provider_label,
                model=tts_request.model,
                tts_characters=len(text),
                limits=self.budget_limits,
                lease_token=lease_token,
            )
        except JournalSubmitBlocked as exc:
            raise StepBlocked(exc.code, str(exc)) from exc
        if reservation.kind == "cached":
            assert reservation.receipt is not None
            restored = await self._resolve_tts_output_from_receipt(
                reservation.receipt,
                fallback_text=text,
                fallback_voice_id=voice_id,
                fallback_model=tts_request.model,
            )
            if restored is None:
                raise StepBlocked(
                    "TTS_OUTPUT_MISSING",
                    "A completed TTS receipt exists but its audio is unavailable.",
                )
            if fact_bundle is not None:
                echoed = (
                    str(restored.get("data", {}).get("text"))
                    if isinstance(restored.get("data"), dict)
                    and restored["data"].get("text") is not None
                    else None
                )
                recheck = validate_voiceover_for_tts(
                    voiceover_text=text,
                    upstream_claims=_prior_script_fact_claims(project),
                    bundle=fact_bundle,
                    echoed_text=echoed,
                )
                if not recheck.passed:
                    detail = "; ".join(item.message for item in recheck.findings[:3])
                    raise StepBlocked(
                        "FACT_GATE_BLOCKED",
                        f"Fact gate blocked cached tts_audio receipt: {detail}",
                        output={"fact_gate": recheck.to_dict()},
                    )
                restored["fact_gate"] = recheck.to_dict()
            return restored
        attempt_id = reservation.attempt_id
        try:
            await ensure_paid_calls_enabled("tts")
        except StepBlocked as exc:
            if attempt_id is not None:
                await self.journal.mark_submit_rejected(
                    attempt_id,
                    project_id=project.id,
                    step_key=StepKey.TTS_AUDIO.value,
                    operation="tts",
                    error_code=exc.code,
                    error_detail=redact_text(str(exc)),
                )
            raise
        target_duration = target_video_duration(project)
        try:
            result = await active_tts.synthesize(tts_request)
        except TtsProviderError as exc:
            if exc.submit_outcome == "not_accepted":
                if attempt_id is not None:
                    await self.journal.mark_submit_rejected(
                        attempt_id,
                        project_id=project.id,
                        step_key=StepKey.TTS_AUDIO.value,
                        operation="tts",
                        error_code=exc.code,
                        error_detail=redact_text(str(exc)),
                    )
                raise StepExecutionFailed(exc.code, str(exc)) from exc
            if attempt_id is not None:
                await self.journal.mark_submit_unreconciled(
                    attempt_id,
                    error_code=exc.code,
                    error_detail=redact_text(str(exc)),
                )
            raise StepBlocked(
                "TTS_SUBMIT_UNRECONCILED",
                "TTS submit outcome is unknown. Reconcile it before retrying.",
            ) from exc
        except Exception as exc:
            if attempt_id is not None:
                await self.journal.mark_submit_unreconciled(
                    attempt_id,
                    error_code="TTS_SUBMIT_UNRECONCILED",
                    error_detail=redact_text(str(exc)),
                )
            raise
        if attempt_id is not None:
            await self.journal.mark_submit_accepted(attempt_id)
        if (
            result.duration_seconds is not None
            and result.duration_seconds > target_duration + _TTS_DURATION_TOLERANCE_SECONDS
        ):
            # Q2=A: TTS already synthesized and incurred real cost -> settle ledger,
            # mark status="failed" so output unit caps are NOT burned, never refund paid_submits.
            tts_fail_units = {
                "characters": len(text),
                "seconds": result.duration_seconds,
            }
            tts_fail_receipt = await self._fail_after_accept_receipt(
                attempt_id=attempt_id,
                error_code="TTS_AUDIO_TOO_LONG",
                error_detail=(
                    f"Voiceover {result.duration_seconds:.2f}s exceeded "
                    f"target {target_duration:.2f}s."
                ),
                settle_instead_of_release=True,
                actual_units=tts_fail_units,
            )
            if not tts_fail_receipt:
                tts_fail_receipt = _price_card_cost_fallback(
                    operation="tts",
                    model=result.model,
                    units=tts_fail_units,
                )
            await self.journal.record_provider_completed(
                project.id,
                StepKey.TTS_AUDIO.value,
                {
                    "operation": "tts",
                    "provider": provider_label,
                    "model": result.model,
                    "task_id": None,
                    "units": tts_fail_units,
                    "status": "failed",
                    "error_code": "TTS_AUDIO_TOO_LONG",
                    **tts_fail_receipt,
                },
            )
            raise StepExecutionFailed(
                "TTS_AUDIO_TOO_LONG",
                "The synthesized voiceover is "
                f"{result.duration_seconds:.2f}s but the target video is "
                f"{target_duration:.2f}s. Shorten the script voiceover.",
            )
        audio_dir = self._project_root(project.id) / "audio"
        audio_dir.mkdir(parents=True, exist_ok=True)
        stable_path = audio_dir / f"tts_audio.{response_format}"
        stable_path.write_bytes(result.audio)
        audio_storage_path = str(stable_path.relative_to(self.output_root))
        storage_sync = await self._sync_to_object_store(
            audio_storage_path,
            stable_path,
            content_type=result.mime_type,
            project_id=project.id,
            step_key=StepKey.TTS_AUDIO.value,
        )
        data = {
            "text": text,
            "voice_id": voice_id,
            "storage_path": audio_storage_path,
            "sha256": hashlib.sha256(result.audio).hexdigest(),
            "size_bytes": len(result.audio),
            "mime_type": result.mime_type,
            "duration_seconds": result.duration_seconds,
            "target_duration_seconds": target_duration,
            "tts_provider_mode": tts_provider_mode,
            "storage_sync": storage_sync,
        }
        units = {
            "characters": len(text),
            "seconds": result.duration_seconds,
        }
        await self.journal.record_tts_completed(
            project.id,
            StepKey.TTS_AUDIO.value,
            input_digest,
            {
                **data,
                "provider": provider_label,
                "model": result.model,
                "units": units,
            },
        )
        tts_cost_receipt = await self._settle_cost_receipt(
            attempt_id=attempt_id,
            operation="tts",
            model=result.model,
            units=units,
            resolution=None,
        )
        await self.journal.record_provider_completed(
            project.id,
            StepKey.TTS_AUDIO.value,
            {
                "operation": "tts",
                "provider": provider_label,
                "model": result.model,
                "task_id": None,
                "units": units,
                "storage_path": data["storage_path"],
                "sha256": data["sha256"],
                "storage_sync": storage_sync,
                "status": "succeeded",
                **tts_cost_receipt,
            },
        )
        output: dict[str, Any] = {
            "step": StepKey.TTS_AUDIO.value,
            "provider": provider_label,
            "model": result.model,
            "data": data,
        }
        if tts_fact_gate_dict is not None:
            output["fact_gate"] = tts_fact_gate_dict
        return output

    async def _assemble(
        self,
        project: VideoProject,
        *,
        fact_bundle: FactSnapshotBundle | None = None,
    ) -> dict[str, Any]:
        clips = await self._resolve_clip_paths(project)
        if not clips:
            footage = _asset_for(project, AssetKind.LIVE_FOOTAGE) or _asset_for(
                project,
                AssetKind.SOURCE_VIDEO,
            )
            footage_path = (
                await self._resolve_asset_path(footage, project_id=project.id)
                if footage is not None
                else None
            )
            if footage_path is None:
                raise StepBlocked(
                    "NO_CLIPS_AVAILABLE",
                    "No completed video clips or uploaded footage are available to assemble.",
                )
            clips = [footage_path]
        from app.domain.media.music_catalog import resolve_project_music_selection
        from app.domain.video.aspect_ratio import ALLOWED_FIT_MODES, resolve_output_dimensions
        from app.domain.video.avatar_rights import build_implicit_ai_disclosure_metadata
        from app.domain.video.locales import normalize_locale_bcp47

        default_w, default_h = resolve_output_dimensions(
            None,
            aspect_ratio=str(project.brief.get("aspect_ratio") or "9:16"),
            quality_tier=str(project.brief.get("quality_tier") or "standard"),
        )
        width = _brief_int(project.brief, "width", default_w)
        height = _brief_int(project.brief, "height", default_h)
        fps = _brief_int(project.brief, "fps", 30)
        raw_fit_mode = str(project.brief.get("fit_mode") or "pad").strip().lower()
        fit_mode = raw_fit_mode if raw_fit_mode in ALLOWED_FIT_MODES else "pad"
        raw_anchor = str(project.brief.get("crop_anchor") or "center").strip().lower()
        crop_anchor = raw_anchor if raw_anchor in {"center", "top", "bottom"} else "center"
        subtitle_locale = normalize_locale_bcp47(str(project.brief.get("language") or "zh-CN"))
        output_path = self._project_root(project.id) / "final.mp4"
        expected_duration = _expected_video_duration(project)
        music_path, music_mix = resolve_project_music_selection(
            brief=project.brief,
            work_dir=self._project_root(project.id),
            duration_seconds=expected_duration,
        )
        transitions = _resolve_assembly_transitions(project.brief, len(clips))
        ai_meta = (
            build_implicit_ai_disclosure_metadata(
                locale=subtitle_locale,
                target_region=str(project.brief.get("target_region") or "") or None,
            )
            if subtitle_locale != "zh-CN"
            else None
        )
        subtitle_fact_gate_dict: dict[str, Any] | None = None
        if fact_bundle is not None:
            cues = _subtitle_cues(project, expected_duration)
            cta_lines = _cta_lines(project)
            sub_gate = validate_subtitle_cues(
                cues=cues,
                has_cta_cue=bool(cta_lines),
                bundle=fact_bundle,
            )
            if not sub_gate.passed:
                detail = "; ".join(item.message for item in sub_gate.findings[:3])
                raise StepBlocked(
                    "FACT_GATE_BLOCKED",
                    f"Fact gate blocked assemble_final subtitles: {detail}",
                    output={"fact_gate": sub_gate.to_dict()},
                )
            subtitle_fact_gate_dict = sub_gate.to_dict()
        subtitle_path, subtitle_cue_count = _write_subtitles(
            project,
            self.output_root,
            expected_duration,
            project_dir=self._project_root(project.id),
        )
        try:
            result = await self.assembler.compose(
                MediaAssemblyRequest(
                    clips=tuple(clips),
                    output_path=output_path,
                    width=width,
                    height=height,
                    fps=fps,
                    voiceover_path=await self._resolve_voiceover_path(project),
                    music_path=music_path,
                    music_volume=music_mix.music_volume,
                    enable_music_ducking=music_mix.enable_music_ducking,
                    music_fade_in_seconds=music_mix.music_fade_in_seconds,
                    music_fade_out_seconds=music_mix.music_fade_out_seconds,
                    transitions=transitions,
                    subtitles_path=subtitle_path,
                    fit_mode=fit_mode,  # type: ignore[arg-type]
                    crop_anchor=crop_anchor,  # type: ignore[arg-type]
                    subtitle_locale=subtitle_locale,
                    ai_disclosure_metadata=ai_meta,
                )
            )
        except MediaAssemblyError as exc:
            raise StepExecutionFailed(exc.code, str(exc)) from exc
        voiceover_duration = _step_duration(project, StepKey.TTS_AUDIO)
        video_duration = _step_duration(project, StepKey.SEEDANCE_CLIPS)
        if video_duration is None:
            video_duration = _asset_duration(
                project,
                AssetKind.LIVE_FOOTAGE,
            ) or _asset_duration(project, AssetKind.SOURCE_VIDEO)
        audio_truncated = (
            voiceover_duration is not None
            and result.duration_seconds is not None
            and voiceover_duration > result.duration_seconds + 0.1
        )
        quality: dict[str, Any] = {"available": False}
        if self.quality_probe is not None:
            try:
                measured = await self.quality_probe.measure(result.path)
            except MediaQualityError as exc:
                quality = {"available": False, "error_code": exc.code}
            else:
                quality = {
                    "available": True,
                    "mean_volume_db": measured.mean_volume_db,
                    "max_volume_db": measured.max_volume_db,
                    "silence_seconds": measured.silence_seconds,
                    "black_seconds": measured.black_seconds,
                    "first_second_black_seconds": measured.first_second_black_seconds,
                    "first_second_black_verdict": measured.first_second_black_verdict,
                    "first_second_black_detail": measured.first_second_black_detail,
                    "has_audio": measured.has_audio,
                }
                if measured.black_intervals:
                    quality["black_intervals"] = [
                        list(pair) for pair in measured.black_intervals
                    ]
        final_storage_path = str(result.path.relative_to(self.output_root))
        sync_states: list[StorageSyncState] = [
            await self._sync_to_object_store(
                final_storage_path,
                result.path,
                content_type="video/mp4",
                project_id=project.id,
                step_key=StepKey.ASSEMBLE_FINAL.value,
            )
        ]
        subtitle_storage_path = (
            str(subtitle_path.relative_to(self.output_root)) if subtitle_path is not None else None
        )
        if subtitle_path is not None and subtitle_storage_path is not None:
            sync_states.append(
                await self._sync_to_object_store(
                    subtitle_storage_path,
                    subtitle_path,
                    content_type=(
                    "text/x-ssa" if subtitle_path.suffix.lower() in {".ass", ".ssa"} else "application/x-subrip"
                ),
                    project_id=project.id,
                    step_key=StepKey.ASSEMBLE_FINAL.value,
                )
            )
        storage_sync = _aggregate_storage_sync(sync_states)
        subtitle_bytes = subtitle_path.read_bytes() if subtitle_path is not None else None
        output: dict[str, Any] = {
            "step": StepKey.ASSEMBLE_FINAL.value,
            "data": {
                "storage_path": final_storage_path,
                "sha256": result.sha256,
                "size_bytes": result.path.stat().st_size,
                "duration_seconds": result.duration_seconds,
                "width": result.width,
                "height": result.height,
                "has_audio": result.has_audio,
                "has_music": music_path is not None,
                "voiceover_duration_seconds": voiceover_duration,
                "video_duration_seconds": video_duration,
                "audio_truncated": audio_truncated,
                "has_subtitles": subtitle_path is not None,
                "subtitle_path": subtitle_storage_path,
                "subtitle_sha256": (
                    hashlib.sha256(subtitle_bytes).hexdigest()
                    if subtitle_bytes is not None
                    else None
                ),
                "subtitle_size_bytes": (
                    len(subtitle_bytes) if subtitle_bytes is not None else None
                ),
                "subtitle_cue_count": subtitle_cue_count,
                "quality": quality,
                "storage_sync": storage_sync,
            },
        }
        if subtitle_fact_gate_dict is not None:
            output["fact_gate"] = subtitle_fact_gate_dict
        return output


_VOICE_KEYS = ("voiceover", "narration", "script", "text")


def _short_idempotency_key(project_id: UUID, step_key: str, input_digest: str) -> str:
    raw = f"{project_id}:{step_key}:{input_digest}".encode()
    return hashlib.sha256(raw).hexdigest()[:48]


def _build_tts_request(
    project: VideoProject,
    *,
    tts_model: str = DEFAULT_TTS_MODEL,
    default_voice_id: str = "",
    language: str = "zh-CN",
) -> TtsRequest:
    text = _voiceover_text(project)
    if not text:
        raise StepBlocked(
            "TTS_TEXT_MISSING",
            "No voiceover, narration, script or text is available for TTS.",
        )
    voice_id = _voice_id(project) or default_voice_id.strip()
    if not voice_id:
        raise StepBlocked(
            "TTS_VOICE_REQUIRED",
            "Set brief.voice_id or REM_TENCENT_MPS_VOICE_ID.",
        )
    response_format_value = str(project.brief.get("tts_format") or "mp3").lower()
    if response_format_value not in {"mp3", "wav", "opus"}:
        raise StepExecutionFailed(
            "TTS_INPUT_INVALID",
            "tts_format must be mp3, wav or opus.",
        )
    response_format = cast(Literal["mp3", "wav", "opus"], response_format_value)
    try:
        speed = float(project.brief.get("tts_speed") or 1.0)
    except (TypeError, ValueError) as exc:
        raise StepExecutionFailed(
            "TTS_INPUT_INVALID",
            "tts_speed must be a number.",
        ) from exc
    return TtsRequest(
        model=tts_model,
        text=text,
        voice=voice_id,
        response_format=response_format,
        speed=speed,
        language=language,
    )


def _resolve_assembly_transitions(
    brief: dict[str, Any],
    clip_count: int,
) -> tuple[Any, ...]:
    """Build TransitionSpec tuple for multi-clip legacy assembly (W6-I3 / §3.5.4)."""
    from app.ports.media_assembly import TransitionSpec

    if clip_count <= 1:
        return ()
    needed = clip_count - 1
    raw_list = brief.get("transitions")
    if isinstance(raw_list, list) and raw_list:
        specs: list[TransitionSpec] = []
        for idx in range(needed):
            entry = raw_list[idx] if idx < len(raw_list) else {}
            if isinstance(entry, dict):
                t_type = str(entry.get("transition_type") or entry.get("type") or "none").strip().lower()
                try:
                    t_dur = float(entry.get("duration_seconds") or 0.0)
                except (TypeError, ValueError):
                    t_dur = 0.0
                specs.append(TransitionSpec(transition_type=t_type, duration_seconds=t_dur if t_type != "none" else 0.0))
            else:
                specs.append(TransitionSpec())
        return tuple(specs)
    raw_type = str(brief.get("transition_type") or "").strip().lower()
    if not raw_type or raw_type == "none":
        return ()
    try:
        raw_dur = float(brief.get("transition_duration_seconds") or 0.25)
    except (TypeError, ValueError):
        raw_dur = 0.25
    clamped_dur = max(0.05, min(1.0, raw_dur))
    return tuple(
        TransitionSpec(transition_type=raw_type, duration_seconds=clamped_dur)
        for _ in range(needed)
    )


def compute_tts_input_digest(
    project: VideoProject,
    *,
    tts_model: str = DEFAULT_TTS_MODEL,
    default_voice_id: str = "",
) -> str | None:
    try:
        request = _build_tts_request(
            project,
            tts_model=tts_model,
            default_voice_id=default_voice_id,
        )
    except (StepBlocked, StepExecutionFailed):
        return None
    return canonical_digest(request.model_dump(mode="json"))


def _tts_output_from_receipt(
    receipt: dict[str, Any],
    output_root: Path,
    *,
    fallback_text: str,
    fallback_voice_id: str,
    fallback_model: str,
) -> dict[str, Any] | None:
    storage_path = receipt.get("storage_path")
    sha256 = receipt.get("sha256")
    if not isinstance(storage_path, str) or not isinstance(sha256, str):
        return None
    root = output_root.resolve()
    path = (root / storage_path).resolve()
    if not path.is_file() or not path.is_relative_to(root):
        return None
    if hashlib.sha256(path.read_bytes()).hexdigest() != sha256:
        return None
    data = {
        "text": receipt.get("text", fallback_text),
        "voice_id": receipt.get("voice_id", fallback_voice_id),
        "storage_path": storage_path,
        "sha256": sha256,
        "size_bytes": receipt.get("size_bytes"),
        "mime_type": receipt.get("mime_type"),
        "duration_seconds": receipt.get("duration_seconds"),
        "target_duration_seconds": receipt.get("target_duration_seconds"),
    }
    return {
        "step": StepKey.TTS_AUDIO.value,
        "provider": receipt.get("provider", "tts"),
        "model": receipt.get("model", fallback_model),
        "data": data,
    }


def _aggregate_storage_sync(states: list[StorageSyncState]) -> StorageSyncState:
    if any(state == "local_only_degraded" for state in states):
        return "local_only_degraded"
    if states and all(state == "synced" for state in states):
        return "synced"
    return "local_only"


def _extract_reasoning_tokens(usage: Any) -> int | None:
    if not isinstance(usage, dict):
        return None
    details = usage.get("completion_tokens_details")
    raw = details.get("reasoning_tokens") if isinstance(details, dict) else None
    if raw is None:
        raw = usage.get("reasoning_tokens")
    if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0:
        return raw
    return None


def _resolve_text_model_hint(provider: object) -> str:
    used = getattr(provider, "used_model", None)
    if isinstance(used, str) and used.strip():
        return used.strip()
    providers = getattr(provider, "_providers", None)
    if isinstance(providers, (list, tuple)) and providers:
        first = providers[0]
        if isinstance(first, (list, tuple)) and len(first) >= 2 and isinstance(first[1], str):
            return first[1].strip()
    model = getattr(provider, "model", None)
    if isinstance(model, str) and model.strip():
        return model.strip()
    return "fake-text"


def _price_card_cost_fallback(
    *,
    operation: BillingOperation,
    model: str,
    units: dict[str, Any],
    resolution: str | None = None,
    usage_estimated: bool = False,
) -> dict[str, Any]:
    try:
        quote = get_default_price_card_registry().quote(
            operation=operation,
            model=model,
            units=units,
            resolution=resolution,
            enforce_cost_cap=False,
            usage_estimated=usage_estimated,
        )
        return quote.to_receipt_fields()
    except PriceCardError:
        return {
            "price_card_version": DEFAULT_PRICE_CARD_VERSION,
            "pricing_mode": "synthetic",
            "cost_basis": "unpriced_model",
            "currency": "CNY",
            "credits": 0,
            "estimated_cost": None,
            "estimated_cost_cny": None,
            "cost_per_credit_cny": None,
            "cost_cap_breach_post_hoc": False,
            "usage_estimated": usage_estimated,
            "live_charge_applied": False,
        }


def _unpriced_cost() -> dict[str, Any]:
    return {
        "estimated_cost": None,
        "currency": None,
        "cost_basis": "unpriced",
    }


def _asset_for(
    project: VideoProject,
    kind: AssetKind,
) -> VideoProjectAsset | None:
    for asset in reversed(project.assets):
        if asset.kind is kind:
            return asset
    return None


def _asset_path(
    asset: VideoProjectAsset,
    output_root: Path,
) -> Path | None:
    root = output_root.resolve()
    candidate = (root / asset.storage_path).resolve()
    if candidate.is_file() and candidate.is_relative_to(root):
        return candidate
    return None


def _asset_duration(project: VideoProject, kind: AssetKind) -> float | None:
    asset = _asset_for(project, kind)
    if asset is None:
        return None
    return asset.duration_seconds


def _target_video_duration(project: VideoProject) -> float:
    try:
        duration = float(project.brief.get("duration_seconds") or 5.0)
    except (TypeError, ValueError):
        duration = 5.0
    footage_duration = _asset_duration(
        project,
        AssetKind.LIVE_FOOTAGE,
    ) or _asset_duration(project, AssetKind.SOURCE_VIDEO)
    if footage_duration is not None and footage_duration > 0:
        duration = min(duration, footage_duration)
    return max(1.0, min(duration, 60.0))


def target_video_duration(project: VideoProject) -> float:
    return _target_video_duration(project)


def _step_duration(project: VideoProject, step_key: StepKey) -> float | None:
    data = _prior_step_data(project, step_key)
    if data is None:
        return None
    value = data.get("duration_seconds")
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _voiceover_text(project: VideoProject) -> str:
    for key in _VOICE_KEYS:
        value = project.brief.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    for source in (StepKey.SCRIPTS, StepKey.STORYBOARDS):
        data = _prior_step_data(project, source)
        if data is not None:
            candidate = _text_from_mapping(data)
            if candidate:
                return candidate
    for item in reversed(project.steps[: project.current_step_index]):
        output = item.output
        if not isinstance(output, dict):
            continue
        data = output.get("data")
        if isinstance(data, dict):
            candidate = _text_from_mapping(data)
            if candidate:
                return candidate
        candidate = _text_from_mapping(output)
        if candidate:
            return candidate
    return ""


def _text_from_mapping(mapping: dict[str, Any]) -> str:
    for key in _VOICE_KEYS:
        value = mapping.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    shots = mapping.get("shots")
    if isinstance(shots, list):
        joined = " ".join(
            shot["voiceover"].strip()
            for shot in shots
            if isinstance(shot, dict)
            and isinstance(shot.get("voiceover"), str)
            and shot["voiceover"].strip()
        )
        if joined:
            return joined
    items = mapping.get("items")
    if isinstance(items, list):
        joined = " ".join(item.strip() for item in items if isinstance(item, str) and item.strip())
        if joined:
            return joined
    summary = mapping.get("summary")
    if isinstance(summary, str) and summary.strip():
        return summary.strip()
    return ""


def _voice_id(project: VideoProject) -> str:
    for key in ("voice_id", "voice", "tts_voice_id"):
        value = project.brief.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _voiceover_path(project: VideoProject, output_root: Path) -> Path | None:
    root = output_root.resolve()
    for item in reversed(project.steps):
        output = item.output
        if not isinstance(output, dict):
            continue
        data = output.get("data")
        if not isinstance(data, dict):
            continue
        storage_path = data.get("storage_path")
        if not isinstance(storage_path, str) or "audio/" not in storage_path:
            continue
        candidate = (root / storage_path).resolve()
        if candidate.is_file() and candidate.is_relative_to(root):
            return candidate
    return None


def _expected_video_duration(project: VideoProject) -> float:
    duration = _step_duration(project, StepKey.SEEDANCE_CLIPS)
    if duration is None:
        duration = _asset_duration(
            project,
            AssetKind.LIVE_FOOTAGE,
        ) or _asset_duration(project, AssetKind.SOURCE_VIDEO)
    if duration is None or duration <= 0:
        duration = target_video_duration(project)
    return duration


def _shot_subtitle_text(shot: dict[str, Any]) -> str:
    for key in ("on_screen_text", "voiceover"):
        value = shot.get(key)
        if not isinstance(value, str):
            continue
        text = " ".join(value.split())
        if text and any(character.isalnum() or character.isalpha() for character in text):
            return text
    return ""


def _cta_lines(project: VideoProject) -> list[str]:
    lines: list[str] = []
    for key in ("brand_name", "cta_text", "product_url"):
        value = project.brief.get(key)
        if isinstance(value, str) and value.strip():
            lines.append(" ".join(value.split()))
    return lines


def _strip_cta(text: str, cta_lines: list[str]) -> str:
    for line in cta_lines:
        text = text.replace(line, " ")
    return " ".join(text.split())


def _subtitle_cues(
    project: VideoProject,
    expected_duration: float,
) -> list[tuple[float, float, str]]:
    shots: list[dict[str, Any]] = []
    for source in (StepKey.STORYBOARDS, StepKey.SCRIPTS, StepKey.REMIX_SCRIPT):
        data = _prior_step_data(project, source)
        if data is None:
            continue
        candidate = data.get("shots")
        if isinstance(candidate, list):
            shots = [shot for shot in candidate if isinstance(shot, dict)]
            if shots:
                break
    cta_lines = _cta_lines(project)
    cues: list[tuple[float, float, str]] = []
    cursor = 0.0
    for shot in shots:
        try:
            shot_duration = float(shot.get("duration_seconds") or 0)
        except (TypeError, ValueError):
            shot_duration = 0.0
        if shot_duration <= 0:
            shot_duration = max(1.0, expected_duration / max(len(shots), 1))
        start = cursor
        end = min(cursor + shot_duration, expected_duration)
        text = _strip_cta(_shot_subtitle_text(shot), cta_lines)
        if text and end > start:
            cues.append((start, end, text))
        cursor += shot_duration
    if cta_lines:
        cta_duration = min(1.5, max(0.8, expected_duration * 0.3))
        cta_start = max(0.0, expected_duration - cta_duration)
        if cues and cta_start < cues[-1][1]:
            last_start, _last_end, last_text = cues[-1]
            if cta_start > last_start:
                cues[-1] = (last_start, cta_start, last_text)
            else:
                cues.pop()
        if cta_start < expected_duration:
            cues.append((cta_start, expected_duration, "\n".join(cta_lines)))
    return cues


def _srt_timestamp(seconds: float) -> str:
    milliseconds = max(0, round(seconds * 1000))
    hours, remainder = divmod(milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    secs, millis = divmod(remainder, 1_000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def _write_subtitles(
    project: VideoProject,
    output_root: Path,
    expected_duration: float,
    *,
    project_dir: Path | None = None,
) -> tuple[Path | None, int]:
    cues = _subtitle_cues(project, expected_duration)
    if not cues:
        return None, 0
    base_dir = project_dir if project_dir is not None else output_root / str(project.id)
    brief = project.brief if isinstance(project.brief, dict) else {}
    from app.domain.video.locales import normalize_locale_bcp47

    norm_locale = normalize_locale_bcp47(str(brief.get("language") or "zh-CN"))
    raw_sub_fmt = str(brief.get("subtitle_format") or "").strip().lower()
    use_ass = raw_sub_fmt == "ass" or (
        raw_sub_fmt != "srt" and (norm_locale.startswith("en") or bool(brief.get("platform")))
    )
    if use_ass:
        from app.domain.video.ass_subtitles import SubtitleCue, render_ass_subtitles

        path = base_dir / "subtitles" / "assemble_final.ass"
        path.parent.mkdir(parents=True, exist_ok=True)
        ass_cues = [
            SubtitleCue(start_seconds=start, end_seconds=end, text=text, kind="claim")
            for start, end, text in cues
        ]
        path.write_text(
            render_ass_subtitles(
                ass_cues,
                locale=norm_locale,
                platform=str(brief.get("platform") or "") or None,
            ),
            encoding="utf-8",
        )
        return path, len(cues)
    path = base_dir / "subtitles" / "assemble_final.srt"
    path.parent.mkdir(parents=True, exist_ok=True)
    blocks = [
        f"{index}\n{_srt_timestamp(start)} --> {_srt_timestamp(end)}\n{text}\n"
        for index, (start, end, text) in enumerate(cues, start=1)
    ]
    path.write_text("\n".join(blocks), encoding="utf-8")
    return path, len(cues)


_IMAGE_PROMPT_KEYS = ("image_prompt", "prompt", "visual_prompt", "description")


def _prior_step_data(project: VideoProject, step_key: StepKey) -> dict[str, Any] | None:
    for item in reversed(project.steps[: project.current_step_index]):
        if item.key is not step_key or not isinstance(item.output, dict):
            continue
        data = item.output.get("data")
        if isinstance(data, dict):
            return data
        return item.output
    return None


def _image_prompt(project: VideoProject, step: VideoProjectStep) -> str:
    explicit = project.brief.get("image_prompt")
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip()
    preferred = {
        StepKey.KEYFRAME_IMAGES: (StepKey.STORYBOARDS, StepKey.SCRIPTS),
        StepKey.THUMBNAIL_IMAGES: (
            StepKey.THUMBNAIL_PROMPTS,
            StepKey.STORYBOARDS,
        ),
    }.get(step.key, ())
    for source in preferred:
        data = _prior_step_data(project, source)
        if data is not None:
            candidate = _image_text_from_mapping(data)
            if candidate:
                return candidate
    for item in reversed(project.steps[: project.current_step_index]):
        output = item.output
        if not isinstance(output, dict):
            continue
        data = output.get("data")
        if isinstance(data, dict):
            candidate = _image_text_from_mapping(data)
            if candidate:
                return candidate
        candidate = _image_text_from_mapping(output)
        if candidate:
            return candidate
    for key in ("image_prompt", "prompt", "product_name", "title"):
        value = project.brief.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _image_text_from_mapping(mapping: dict[str, Any]) -> str:
    for key in _IMAGE_PROMPT_KEYS:
        value = mapping.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    shots = mapping.get("shots")
    if isinstance(shots, list):
        for shot in shots:
            if not isinstance(shot, dict):
                continue
            visual = shot.get("visual")
            if isinstance(visual, str) and visual.strip():
                return visual.strip()
    items = mapping.get("items")
    if isinstance(items, list):
        joined = " ".join(item.strip() for item in items if isinstance(item, str) and item.strip())
        if joined:
            return joined
    summary = mapping.get("summary")
    if isinstance(summary, str) and summary.strip():
        return summary.strip()
    return ""


def _image_size(project: VideoProject) -> str:
    explicit = project.brief.get("image_size")
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip()
    aspect_ratio = str(project.brief.get("aspect_ratio") or "1:1")
    return {
        "9:16": "1024x1792",
        "16:9": "1792x1024",
        "1:1": "1024x1024",
        "3:4": "1024x1365",
        "4:3": "1365x1024",
        "2:3": "1024x1536",
        "3:2": "1536x1024",
    }.get(aspect_ratio, "1024x1024")


def _reference_images(project: VideoProject) -> tuple[str, ...]:
    values = project.brief.get("reference_images")
    if isinstance(values, (list, tuple)):
        return tuple(value.strip() for value in values if isinstance(value, str) and value.strip())
    for key in ("reference_image_url", "product_image_url", "source_image_url"):
        value = project.brief.get(key)
        if isinstance(value, str) and value.strip():
            return (value.strip(),)
    return ()


def _brief_int(brief: dict[str, Any], key: str, default: int) -> int:
    """int(brief[key] or default) with fail-closed handling for garbage values.

    Falsy values fall back to the default (preserving the previous ``or``
    semantics); a non-falsy value that cannot be parsed raises
    StepExecutionFailed so the step lands in a failed state instead of
    crash-looping in RUNNING.
    """
    raw = brief.get(key)
    if not raw:
        return default
    try:
        return int(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise StepExecutionFailed(
            "VIDEO_INPUT_INVALID",
            f"brief.{key} must be an integer, got {raw!r}.",
        ) from exc


def _optional_int(value: object) -> int | None:
    if value is None:
        return None
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return None


def _image_suffix(mime_type: str) -> str:
    return {
        "image/png": ".png",
        "image/jpeg": ".jpg",
        "image/webp": ".webp",
    }.get(mime_type, ".png")


def _sniff_image_mime(data: bytes) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return "image/png"


def _first_image_data_uri(
    project: VideoProject,
    output_root: Path,
) -> str | None:
    root = output_root.resolve()
    for item in reversed(project.steps[: project.current_step_index]):
        output = item.output
        if not isinstance(output, dict):
            continue
        data = output.get("data")
        if not isinstance(data, dict):
            continue
        images = data.get("images")
        if not isinstance(images, list):
            continue
        for image in images:
            if not isinstance(image, dict):
                continue
            storage_path = image.get("storage_path")
            if not isinstance(storage_path, str):
                continue
            candidate = (root / storage_path).resolve()
            if not candidate.is_file() or not candidate.is_relative_to(root):
                continue
            payload = candidate.read_bytes()
            if len(payload) > 10 * 1024 * 1024:
                continue
            mime_type = image.get("mime_type")
            if not isinstance(mime_type, str) or not mime_type.startswith("image/"):
                mime_type = _sniff_image_mime(payload)
            encoded = base64.b64encode(payload).decode("ascii")
            return f"data:{mime_type};base64,{encoded}"
    return None


def _prior_script_fact_claims(project: VideoProject) -> list[dict[str, Any]]:
    for source in (StepKey.STORYBOARDS, StepKey.SCRIPTS, StepKey.REMIX_SCRIPT, StepKey.FAST_DRAFT):
        for item in reversed(project.steps[: project.current_step_index]):
            if item.key is not source or not isinstance(item.output, dict):
                continue
            gate = item.output.get("fact_gate")
            if isinstance(gate, dict) and isinstance(gate.get("claims"), list):
                return [c for c in gate["claims"] if isinstance(c, dict)]
    return []


def _project_voiceover_mode(project: VideoProject) -> VoiceoverMode:
    brief = project.brief if isinstance(project.brief, dict) else {}
    raw_mode = brief.get("voiceover_mode")
    if raw_mode in {"strict_verbatim", "embedded_claim"}:
        return cast(VoiceoverMode, raw_mode)
    pattern_key = brief.get("pattern_key") or brief.get("creative_pattern_key")
    if isinstance(pattern_key, str) and is_v2_pattern_key(pattern_key):
        return "embedded_claim"
    return "strict_verbatim"


def _schema_for(
    step_key: StepKey,
    *,
    fact_bound: bool = False,
    voiceover_mode: VoiceoverMode = "strict_verbatim",
) -> dict[str, Any]:
    if step_key is StepKey.FAST_DRAFT:
        return _BOUND_FAST_SCHEMA if fact_bound else _FAST_SCHEMA
    if step_key is StepKey.SCRIPTS or step_key is StepKey.REMIX_SCRIPT:
        if fact_bound and voiceover_mode == "embedded_claim":
            return _BOUND_EMBEDDED_SCRIPT_SCHEMA
        return _BOUND_SCRIPT_SCHEMA if fact_bound else _SCRIPT_SCHEMA
    if step_key is StepKey.STORYBOARDS:
        if fact_bound and voiceover_mode == "embedded_claim":
            return _BOUND_EMBEDDED_STORYBOARD_SCHEMA
        return _BOUND_STORYBOARD_SCHEMA if fact_bound else _STORYBOARD_SCHEMA
    if step_key is StepKey.VIDEO_ANALYSIS:
        return _VIDEO_ANALYSIS_SCHEMA
    if step_key is StepKey.CHARACTER_IDENTITY:
        return _CHARACTER_IDENTITY_SCHEMA
    if step_key is StepKey.VLOG_STRATEGY:
        return _VLOG_STRATEGY_SCHEMA
    if step_key is StepKey.VIDEO_PROMPTS:
        return _VIDEO_PROMPT_SCHEMA
    if step_key is StepKey.AUDIT:
        return _AUDIT_SCHEMA
    return _GENERIC_SCHEMA


_SCENE_GUIDANCE = {
    SceneKey.S2_BRAND_CAMPAIGN: (
        "This is a brand campaign. Lead with the brand world, emotional tone, "
        "target audience and one key message. Do not turn it into a product "
        "specification sheet or a direct-response sales script."
    ),
    SceneKey.S3_INFLUENCER_REMIX: (
        "This is an influencer remix. Treat the uploaded source video as the "
        "reference for hook, pacing and shot rhythm. Rewrite in the creator's "
        "voice, integrate the product naturally, and do not copy protected "
        "dialogue, music or a real person's identity."
    ),
    SceneKey.S4_LIVE_SHOOT: (
        "This is live-footage packaging. The uploaded footage is the only "
        "visual source. Write voiceover and on-screen text that fit its real "
        "duration and visible shots. Do not invent shots, people or claims "
        "that are not in the footage."
    ),
    SceneKey.S5_BRAND_VLOG: (
        "This is a brand VLOG. Build a first-person day-in-the-life story "
        "with a consistent model identity, real locations and the product's "
        "six views. Keep the voice conversational, not an advertisement."
    ),
}
_STEP_GUIDANCE = {
    (SceneKey.S2_BRAND_CAMPAIGN, StepKey.STRATEGY): (
        "Define the campaign idea, audience tension, channel fit and the one "
        "message every shot must reinforce."
    ),
    (SceneKey.S2_BRAND_CAMPAIGN, StepKey.SCRIPTS): (
        "Use a brand-film arc. One key message, emotional proof and a clear "
        "end frame. Keep voiceover within the target duration."
    ),
    (SceneKey.S3_INFLUENCER_REMIX, StepKey.VIDEO_ANALYSIS): (
        "Describe the source video's hook, shot boundaries, pacing, on-screen "
        "text and product relevance. The attached keyframes are representative; "
        "do not infer shots or dialogue that are not supported."
    ),
    (SceneKey.S3_INFLUENCER_REMIX, StepKey.CHARACTER_IDENTITY): (
        "Describe a reusable creator persona for this remix. Do not impersonate "
        "or clone a real person; keep identity, wardrobe and voice constraints "
        "explicit."
    ),
    (SceneKey.S3_INFLUENCER_REMIX, StepKey.REMIX_SCRIPT): (
        "Keep the source video's hook and rhythm, rewrite the spoken line, and "
        "place the product in the first three seconds. No copied dialogue."
    ),
    (SceneKey.S4_LIVE_SHOOT, StepKey.VIDEO_ANALYSIS): (
        "Describe the uploaded footage's actual shot boundaries, visible "
        "actions, on-screen text and usable moments. The attached keyframes are "
        "representative; do not invent missing coverage."
    ),
    (SceneKey.S4_LIVE_SHOOT, StepKey.SCRIPTS): (
        "Write voiceover that fits the uploaded footage duration and only "
        "references what is visible. Do not add generated shots."
    ),
    (SceneKey.S5_BRAND_VLOG, StepKey.VLOG_STRATEGY): (
        "Define the VLOG concept, locations, shot list and exactly six distinct "
        "product views. Keep the story suitable for a consistent model identity."
    ),
    (SceneKey.S5_BRAND_VLOG, StepKey.CHARACTER_IDENTITY): (
        "Define one consistent model identity across every shot: appearance, "
        "wardrobe, voice and constraints. Do not change identity mid-story."
    ),
    (SceneKey.S5_BRAND_VLOG, StepKey.SCRIPTS): (
        "Write a first-person VLOG voiceover that follows the VLOG strategy and "
        "fits the target duration. Keep product claims tied to the brief."
    ),
}


def _asset_context(project: VideoProject) -> list[dict[str, Any]]:
    return [
        {
            "kind": asset.kind.value,
            "duration_seconds": asset.duration_seconds,
            "width": asset.width,
            "height": asset.height,
            "has_audio": asset.has_audio,
            "video_codec": asset.video_codec,
        }
        for asset in project.assets
    ]


def _text_prompt(
    project: VideoProject,
    step: VideoProjectStep,
    *,
    fact_bundle: FactSnapshotBundle | None = None,
    voiceover_mode: VoiceoverMode = "strict_verbatim",
) -> str:
    previous = [
        {"step": item.key.value, "output": item.output}
        for item in project.steps[: project.current_step_index]
        if item.output is not None
    ]
    guidance = _SCENE_GUIDANCE.get(project.scene, "")
    step_guidance = _STEP_GUIDANCE.get((project.scene, step.key), "")
    safe_brief = dict(project.brief)
    if fact_bundle is not None:
        safe_brief["selling_points"] = [
            fact.claim for fact in fact_bundle.selected_facts.values()
        ]
    prompt = (
        f"Scene: {project.scene.value} ({scene_definition(project.scene).label})\n"
        f"Scene guidance: {guidance}\n"
        f"Step: {step.label} ({step.key.value})\n"
        f"Step guidance: {step_guidance}\n"
        f"Brief: {json.dumps(safe_brief, ensure_ascii=False)[:4000]}\n"
        f"Uploaded assets: {json.dumps(_asset_context(project), ensure_ascii=False)}\n"
        f"Previous outputs: {json.dumps(previous, ensure_ascii=False)[:6000]}\n"
    )
    if fact_bundle is not None:
        confirmed_facts = [
            {
                "id": str(fact.id),
                "claim_type": fact.claim_type,
                "claim": fact.claim,
                "status": fact.status.value,
            }
            for fact in fact_bundle.selected_facts.values()
        ]
        excluded_facts = [
            {"id": str(fact.id), "claim": fact.claim}
            for fact in fact_bundle.excluded_facts.values()
        ]
        prompt += (
            f"Bound fact snapshot: {fact_bundle.snapshot.id}\n"
            f"Allowed confirmed/locked facts (exact claim text only): "
            f"{json.dumps(confirmed_facts, ensure_ascii=False)}\n"
            f"Excluded facts (forbidden in all output fields): "
            f"{json.dumps(excluded_facts, ensure_ascii=False)}\n"
        )
    if step.key is StepKey.SCRIPTS or step.key is StepKey.REMIX_SCRIPT:
        target = target_video_duration(project)
        max_words = max(6, int(target * 2.5))
        max_chars = max(10, int(target * 4.0))
        if voiceover_mode == "embedded_claim":
            lang = str(
                safe_brief.get("language")
                or (fact_bundle.locale if fact_bundle is not None else "en-US")
            )
            layout_hint = (
                "Use 6 shots [3,5,6,6,5,5] seconds for 30s"
                if target >= 25
                else "Use 4 shots [3,4,4,4] seconds for 15s"
            )
            prompt += (
                f"Language: {lang}. {layout_hint}. Each shot must include index, "
                "duration_seconds, purpose, recommended_shot_class (T1-T6 enum), "
                "visual, action, camera, voiceover, and voiceover_segments. "
                "Per-shot speaking-rate hard budget reserves a 0.25s breath margin: "
                "en-US <= floor(2.5 * (duration_seconds - 0.25)) words; "
                "zh-CN <= floor(4.0 * (duration_seconds - 0.25)) Chinese characters. "
                f"Whole script must be speakable in {target:.1f} seconds "
                f"and contain at most {max_words} English words or {max_chars} "
                "Chinese characters. One complete clause per shot (no cross-shot TTS). "
                "Never rewrite a confirmed claim to fit a shorter shot; assign a longer "
                "shot duration or select a shorter confirmed claim instead.\n"
            )
        else:
            prompt += (
                "Return 1-3 structured shots. Each shot must include index, "
                "duration_seconds, visual and voiceover. The shot durations must "
                "fit within the target duration. The top-level voiceover field is "
                "the concatenation of the shot voiceovers and is the only text "
                f"that will be spoken; it must be speakable in {target:.1f} seconds "
                f"and contain at most {max_words} English words or {max_chars} "
                "Chinese characters, including punctuation. Prefer one short "
                "clause; put the product name in visual instead of voiceover if "
                "needed. Do not put stage directions or shot descriptions in "
                "voiceover; use visual, summary and items for those.\n"
            )
    elif step.key is StepKey.STORYBOARDS:
        prompt += (
            "Refine the approved scripts shots into a storyboard. Preserve "
            "the shot count, index, duration_seconds and voiceover exactly. "
            "Add camera, action, and on_screen_text to every shot, with concrete "
            "human/hand framing elements and movement suitable for image and video "
            "generation (use exact field names camera and action). Do not add "
            "product claims that are not in the brief or approved script. Do "
            "not put product_url, cta_text or brand_name into on_screen_text; "
            "the server appends the CTA and brand line.\n"
        )
    elif step.key is StepKey.VIDEO_ANALYSIS:
        prompt += (
            "The attached images are representative keyframes from the uploaded "
            "video, in chronological order. Base the analysis on those frames "
            "and the asset metadata. If a detail is not visible, mark it as "
            "unknown instead of inventing it.\n"
        )
    elif step.key is StepKey.AUDIT:
        assembly = _prior_step_data(project, StepKey.ASSEMBLE_FINAL)
        if assembly is not None:
            facts = {
                key: assembly.get(key)
                for key in (
                    "duration_seconds",
                    "voiceover_duration_seconds",
                    "video_duration_seconds",
                    "audio_truncated",
                    "has_audio",
                    "has_subtitles",
                    "subtitle_cue_count",
                    "quality",
                )
            }
            prompt += "Assembly facts: " + json.dumps(facts, ensure_ascii=False) + "\n"
        prompt += (
            "Audit the final artifact using the recorded assembly facts: "
            "duration, audio presence, subtitle presence, loudness, silence and "
            "black-frame measurements. Do not claim a quality check that the "
            "facts do not support. Return pass, warn or fail.\n"
        )
    return prompt + "Produce this step's output as JSON."


async def _validated_motion_video_url(project: VideoProject, guard: SsrfGuard) -> str | None:
    url = _motion_video_url(project)
    if url is None:
        return None
    try:
        return await validate_motion_video_url(url, guard)
    except SourceFetchBlocked as exc:
        raise StepBlocked(
            "MOTION_URL_INVALID",
            "brief.motion_video_url must be a public https URL.",
        ) from exc


def _motion_video_url(project: VideoProject) -> str | None:
    value = project.brief.get("motion_video_url")
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise StepBlocked(
            "MOTION_URL_INVALID",
            "brief.motion_video_url must be a public https URL.",
        )
    url = value.strip()
    parsed = urlparse(url)
    if (
        # Standalone generations enforce https for the same input
        # (_require_https in domain/video/generation.py); the project route
        # once accepted http, which contradicted the SSRF baseline.
        parsed.scheme != "https"
        or not parsed.netloc
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise StepBlocked(
            "MOTION_URL_INVALID",
            "brief.motion_video_url must be a public https URL.",
        )
    return url


def _video_prompt(project: VideoProject) -> str:
    explicit = project.brief.get("video_prompt")
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip()
    for item in reversed(project.steps[: project.current_step_index]):
        output = item.output
        if not isinstance(output, dict):
            continue
        data = output.get("data")
        if isinstance(data, dict) and isinstance(data.get("prompt"), str):
            return data["prompt"]
        if isinstance(data, dict):
            shots = data.get("shots")
            if isinstance(shots, list):
                shot_descriptions: list[str] = []
                for idx, shot in enumerate(shots, start=1):
                    if not isinstance(shot, dict):
                        continue
                    visual = str(shot.get("visual") or shot.get("visual_prompt") or "").strip()
                    action = str(shot.get("action") or "").strip()
                    camera = str(shot.get("camera") or shot.get("camera_motion") or "").strip()
                    parts = [p for p in (visual,) if p]
                    if action and action.lower() not in visual.lower():
                        parts.append(f"Action: {action}")
                    if camera and camera.lower() not in visual.lower():
                        parts.append(f"Camera: {camera}")
                    if parts:
                        shot_descriptions.append(
                            f"Shot {idx}: " + ". ".join(p.rstrip(".") for p in parts)
                            if len(shots) > 1
                            else ". ".join(p.rstrip(".") for p in parts)
                        )
                if shot_descriptions:
                    return " | ".join(shot_descriptions)
        if isinstance(output.get("prompt"), str):
            return output["prompt"]
    brief_prompt = project.brief.get("prompt")
    if isinstance(brief_prompt, str) and brief_prompt.strip():
        return brief_prompt.strip()
    product = project.brief.get("product_name")
    if isinstance(product, str) and product.strip():
        return f"{product}, clean product shot, vertical 9:16, soft light"
    if project.brief.get("pending_product_id"):
        return "Product showcase, clean product shot, vertical 9:16, soft light"
    return f"{project.title}, clean product shot, vertical 9:16, soft light"


def _video_defaults(project: VideoProject, model_id: str) -> tuple[int, str, str]:
    defaults = {
        "pixverse-video-c1": (5, "540p", "9:16"),
        "minimax-video-h3": (5, "768P", "9:16"),
        "kling-video-v3": (5, "720p", "9:16"),
        "kling-video-v4": (5, "720p", "9:16"),
    }
    duration, resolution, aspect_ratio = defaults.get(model_id, (5, "720p", "9:16"))
    return (
        _brief_int(project.brief, "duration_seconds", duration),
        str(project.brief.get("resolution") or resolution),
        str(project.brief.get("aspect_ratio") or aspect_ratio),
    )


def _clip_paths(project: VideoProject, output_root: Path) -> list[Path]:
    paths: list[Path] = []
    for item in project.steps:
        output = item.output
        if not isinstance(output, dict):
            continue
        data = output.get("data")
        if not isinstance(data, dict):
            continue
        storage_path = data.get("storage_path")
        if not isinstance(storage_path, str) or "clips/" not in storage_path:
            continue
        candidate = (output_root / storage_path).resolve()
        if candidate.is_file() and candidate.is_relative_to(output_root):
            paths.append(candidate)
    return paths
