import json
import logging
from typing import Any
from urllib.parse import quote

import httpx

from app.adapters.connectors.ssrf import (
    SourceFetchBlocked,
    SsrfGuard,
    validate_motion_video_url,
)
from app.domain.video.contracts import (
    VideoModelFamily,
    VideoModelSpec,
    VideoTaskState,
    validate_task_id,
    video_model,
)
from app.observability.logging import redact_text
from app.observability.metrics import METRICS_REGISTRY
from app.ports.video_provider import (
    VideoGenerationRequest,
    VideoInputUnsupported,
    VideoOutputInvalid,
    VideoProviderAccountNotReady,
    VideoProviderAuthError,
    VideoProviderRateLimited,
    VideoProviderUnavailable,
    VideoSubmission,
    VideoTaskStatus,
)
from app.settings import settings

LOGGER = logging.getLogger(__name__)
_PIXVERSE_MAX_REFERENCE_IMAGES = 7

# Official Tencent Cloud TokenHub API docs verified 2027-01-02:
# None of Kling, MiniMax, or PixVerse declare `negative_prompt` as a submit input parameter.
# Negative constraints are therefore folded into the positive prompt by `domain/video/prompt_compiler.py`.
TOKENHUB_NEGATIVE_PROMPT_SUPPORTED_ENDPOINTS: frozenset[str] = frozenset()
TOKENHUB_VIDEO_ENDPOINT_DOCS: dict[str, dict[str, Any]] = {
    "kling": {
        "cn_doc": "https://cloud.tencent.com/document/product/1823/135742",
        "intl_doc": "https://www.tencentcloud.com/document/product/1300/83714",
        "supports_negative_prompt": False,
        "prompt_max_chars": {
            "kling-video-v4": 11000,  # EN<=26000, non-EN<=11000, mixed ratio<=1
            "kling-video-v3": 2500,  # i2v<=2500, t2v/omni<=3072 (<=2500 recommended)
            "kling-video-motion-control-v3.0": 2500,
        },
        "notes": "Prompt accepts both positive and negative descriptions; omni-video supports @image_1.",
    },
    "minimax": {
        "cn_doc": "https://cloud.tencent.com/document/product/1823/135737",
        "intl_doc": "https://www.tencentcloud.com/document/product/1300/83715",
        "supports_negative_prompt": False,
        "prompt_max_chars": {
            "minimax-video-h3": 7000,
        },
        "notes": "Unified content array; undeclared fields discouraged; supports bracketed camera tags.",
    },
    "pixverse": {
        "cn_doc": "https://cloud.tencent.com/document/product/1823/135325",
        "intl_doc": "https://www.tencentcloud.com/document/product/1300/83713",
        "supports_negative_prompt": False,
        "prompt_max_chars": {
            "pixverse-video-c1": 5000,
        },
        "notes": "Resp.negative_prompt appears on task query output only, not on submit input tables.",
    },
}


def _maybe_attach_negative_prompt(
    endpoint_path: str,
    payload: dict[str, Any],
    request: VideoGenerationRequest,
) -> dict[str, Any]:
    """Pass `negative_prompt` strictly on officially documented endpoints only."""
    del request
    if endpoint_path not in TOKENHUB_NEGATIVE_PROMPT_SUPPORTED_ENDPOINTS:
        return payload
    return payload


class TokenHubVideoProvider:
    provider_label = "tokenhub"

    def __init__(
        self,
        *,
        client: httpx.AsyncClient,
        base_url: str,
        api_key: str,
        ssrf_guard: SsrfGuard | None = None,
        user_agent: str | None = None,
    ) -> None:
        self.client = client
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.ssrf_guard = ssrf_guard or SsrfGuard()
        self.user_agent = user_agent or settings.provider_user_agent

    async def submit(self, request: VideoGenerationRequest) -> VideoSubmission:
        spec = video_model(request.model)
        self._validate_request(spec, request)
        if request.motion_video_url:
            try:
                await validate_motion_video_url(request.motion_video_url, self.ssrf_guard)
            except SourceFetchBlocked as exc:
                raise VideoInputUnsupported(
                    "motion_video_url must be a public https URL."
                ) from exc
        path, payload = self._submit_payload(spec, request)
        body = await self._post(path, payload, idempotency_key=request.idempotency_key)
        task_id = self._task_id(spec, body)
        return VideoSubmission(
            provider=self.provider_label,
            model=request.model,
            task_id=task_id,
            state=VideoTaskState.QUEUED,
        )

    async def get_status(self, submission: VideoSubmission) -> VideoTaskStatus:
        spec = video_model(submission.model)
        body = await self._get(self._status_path(spec, submission.task_id))
        return self._status(spec, submission.task_id, body)

    def _validate_request(self, spec: VideoModelSpec, request: VideoGenerationRequest) -> None:
        if spec.motion_control:
            if not request.first_frame_url or not request.motion_video_url:
                raise VideoInputUnsupported(
                    "Motion control requires first_frame_url and motion_video_url."
                )
            if (
                request.last_frame_url
                or request.reference_image_urls
                or request.reference_video_url
                or request.base_video_url
            ):
                raise VideoInputUnsupported(
                    "Motion control accepts only one image and one motion video."
                )
            if request.audio:
                raise VideoInputUnsupported("Motion control audio is disabled.")
            if request.duration_seconds not in spec.durations:
                raise VideoInputUnsupported(
                    f"{spec.model_id} does not support {request.duration_seconds}s."
                )
            if request.resolution not in spec.resolutions:
                raise VideoInputUnsupported(
                    f"{spec.model_id} does not support resolution {request.resolution}."
                )
            return

        if request.motion_video_url:
            raise VideoInputUnsupported(
                "motion_video_url is only supported by motion-control models."
            )
        if request.last_frame_url and not request.first_frame_url:
            raise VideoInputUnsupported("last_frame_url requires first_frame_url.")
        if request.duration_seconds not in spec.durations:
            raise VideoInputUnsupported(
                f"{spec.model_id} does not support {request.duration_seconds}s."
            )
        if request.resolution not in spec.resolutions:
            raise VideoInputUnsupported(
                f"{spec.model_id} does not support resolution {request.resolution}."
            )
        if spec.aspect_ratios and request.aspect_ratio not in spec.aspect_ratios:
            raise VideoInputUnsupported(
                f"{spec.model_id} does not support aspect ratio {request.aspect_ratio}."
            )
        if request.audio and not spec.native_audio:
            raise VideoInputUnsupported(f"{spec.model_id} does not support native audio.")
        if request.multi_shot and not spec.multi_shot:
            raise VideoInputUnsupported(f"{spec.model_id} does not support multi-shot.")
        if len(request.reference_image_urls) > 10:
            raise VideoInputUnsupported("At most 10 reference images are supported.")
        has_frames = bool(request.first_frame_url or request.last_frame_url)
        has_references = bool(request.reference_image_urls or request.reference_video_url)

        if spec.model_id == "kling-video-v3" and has_references:
            raise VideoInputUnsupported(
                "kling-video-v3 supports only first/last frame image-to-video."
            )
        if spec.model_id == "kling-video-v4" and request.base_video_url:
            raise VideoInputUnsupported("kling-video-v4 does not support base_video.")
        if spec.model_id == "kling-video-motion-control-v3.0":
            raise VideoInputUnsupported("motion control must use the motion branch.")
        if spec.family is VideoModelFamily.MINIMAX:
            if has_frames and has_references:
                raise VideoInputUnsupported(
                    "MiniMax cannot mix first/last frame with reference assets."
                )
            if spec.model_id == "minimax-video-h3-max" and has_references:
                raise VideoInputUnsupported(
                    "minimax-video-h3-max does not support reference assets."
                )
            if request.base_video_url:
                raise VideoInputUnsupported("MiniMax does not support base_video.")
        if spec.family is VideoModelFamily.PIXVERSE:
            if has_frames and request.reference_image_urls:
                raise VideoInputUnsupported(
                    "PixVerse cannot mix first/last frame with reference images."
                )
            if len(request.reference_image_urls) > _PIXVERSE_MAX_REFERENCE_IMAGES:
                raise VideoInputUnsupported(
                    f"PixVerse supports at most {_PIXVERSE_MAX_REFERENCE_IMAGES} reference images."
                )
            if request.reference_video_url or request.base_video_url:
                raise VideoInputUnsupported("PixVerse does not support reference or base video.")

    @staticmethod
    def _submit_payload(
        spec: VideoModelSpec, request: VideoGenerationRequest
    ) -> tuple[str, dict[str, Any]]:
        if spec.family is VideoModelFamily.KLING:
            path, payload = _kling_payload(spec, request)
        elif spec.family is VideoModelFamily.MINIMAX:
            path, payload = _minimax_payload(request)
        elif spec.family is VideoModelFamily.PIXVERSE:
            path, payload = _pixverse_payload(request)
        else:
            raise VideoInputUnsupported(f"Unsupported video model family: {spec.family}")
        return path, _maybe_attach_negative_prompt(path, payload, request)

    @staticmethod
    def _status_path(spec: VideoModelSpec, task_id: str) -> str:
        try:
            validated = validate_task_id(task_id)
        except ValueError as exc:
            raise VideoInputUnsupported(
                str(exc),
                submit_outcome="not_accepted",
                allow_fallback=False,
            ) from exc
        encoded = quote(validated, safe="")
        if spec.family is VideoModelFamily.KLING:
            return f"/wand/kling/tasks/{encoded}"
        if spec.family is VideoModelFamily.MINIMAX:
            return f"/wand/minimax-video-v2/tasks/{encoded}"
        if spec.family is VideoModelFamily.PIXVERSE:
            return f"/wand/pixverse/tasks/{encoded}"
        raise VideoInputUnsupported(f"Unsupported video model family: {spec.family}")

    @staticmethod
    def _task_id(spec: VideoModelSpec, body: dict[str, Any]) -> str:
        if spec.family is VideoModelFamily.KLING:
            data = body.get("data")
            task_id = data.get("id") if isinstance(data, dict) else None
        elif spec.family is VideoModelFamily.PIXVERSE:
            if body.get("ErrCode") not in (0, None):
                raise VideoInputUnsupported(
                    f"PixVerse rejected the task: {body.get('ErrMsg', 'unknown error')}",
                    submit_outcome="not_accepted",
                    allow_fallback=False,
                )
            response = body.get("Resp")
            task_id = response.get("video_id") if isinstance(response, dict) else None
        else:
            task_id = body.get("task_id")
        if not isinstance(task_id, str) or not task_id:
            raise VideoOutputInvalid(
                "Provider response did not contain a task id.",
                submit_outcome="unknown",
                allow_fallback=False,
            )
        try:
            return validate_task_id(task_id)
        except ValueError as exc:
            raise VideoOutputInvalid(
                f"Provider returned an invalid task id: {exc}",
                submit_outcome="unknown",
                allow_fallback=False,
            ) from exc

    @staticmethod
    def _status(spec: VideoModelSpec, task_id: str, body: dict[str, Any]) -> VideoTaskStatus:
        if spec.family is VideoModelFamily.PIXVERSE:
            response = _dict(body.get("Resp"))
            raw_status = response.get("status")
            if raw_status is None:
                raw_status = body.get("status")
            state = _pixverse_state(raw_status)
            return VideoTaskStatus(
                task_id=task_id,
                state=state,
                output_url=_first_url(response) if state is VideoTaskState.SUCCEEDED else None,
                provider_status=str(raw_status) if raw_status is not None else None,
                error_code="VIDEO_CONTENT_REJECTED" if raw_status == 7 else None,
                error_message=body.get("ErrMsg") if state is VideoTaskState.FAILED else None,
            )
        if spec.family is VideoModelFamily.MINIMAX:
            task = _dict(body.get("task")) or body
            state = _state(task.get("status"))
            return VideoTaskStatus(
                task_id=task_id,
                state=state,
                output_url=_first_url(task.get("content"))
                if state is VideoTaskState.SUCCEEDED
                else None,
                provider_status=_text(task.get("status")),
                usage=_dict(body.get("tokenhub_usage")),
            )
        data = body.get("data")
        item = _first_dict(data)
        raw_status = item.get("status") if item else None
        state = _state(raw_status)
        return VideoTaskStatus(
            task_id=task_id,
            state=state,
            output_url=_first_url(item) if state is VideoTaskState.SUCCEEDED else None,
            provider_status=_text(raw_status),
            error_message=_text(item.get("message")) if item else None,
            usage=_dict(body.get("tokenhub_usage")),
        )

    async def _post(
        self,
        path: str,
        payload: dict[str, Any],
        *,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        headers = self._headers()
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        try:
            response = await self.client.post(
                self.base_url + path,
                headers=headers,
                json=payload,
                timeout=httpx.Timeout(60, connect=10),
            )
        except httpx.TimeoutException as exc:
            raise VideoProviderUnavailable(
                "Video provider request timed out.",
                submit_outcome="unknown",
                allow_fallback=False,
            ) from exc
        except httpx.RequestError as exc:
            raise VideoProviderUnavailable(
                "Video provider request failed.",
                submit_outcome="unknown",
                allow_fallback=False,
            ) from exc
        self._raise_for_status(response)
        return self._json(response)

    async def _get(self, path: str) -> dict[str, Any]:
        try:
            response = await self.client.get(
                self.base_url + path,
                headers=self._headers(),
                timeout=httpx.Timeout(30, connect=10),
            )
        except httpx.TimeoutException as exc:
            raise VideoProviderUnavailable("Video provider status request timed out.") from exc
        except httpx.RequestError as exc:
            raise VideoProviderUnavailable("Video provider status request failed.") from exc
        self._raise_for_status(response)
        return self._json(response)

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "User-Agent": self.user_agent,
        }

    @staticmethod
    def _raise_for_status(response: httpx.Response) -> None:
        if response.status_code < 400:
            return
        message = _provider_message(response)
        if response.status_code == 429:
            raise VideoProviderRateLimited(
                message,
                submit_outcome="not_accepted",
                allow_fallback=True,
            )
        if response.status_code == 402:
            LOGGER.error(
                "upstream provider account not ready (HTTP 402)",
                extra={
                    "event": "provider_account_not_ready",
                    "provider": "tokenhub",
                    "operation": "video",
                    "error_code": "PROVIDER_ACCOUNT_NOT_READY",
                    "status_code": 402,
                    "raw_error": redact_text(message),
                },
            )
            METRICS_REGISTRY.inc_provider_account_not_ready(
                provider="tokenhub",
                operation="video",
            )
            raise VideoProviderAccountNotReady(
                message,
                submit_outcome="not_accepted",
                allow_fallback=False,
            )
        if response.status_code in (400, 422):
            raise VideoInputUnsupported(
                message,
                submit_outcome="not_accepted",
                allow_fallback=False,
            )
        if response.status_code in (401, 403):
            raise VideoProviderAuthError(
                "Video provider authentication failed.",
                submit_outcome="not_accepted",
                allow_fallback=False,
            )
        # 408, 409, 499, any unclassified 4xx, and all 5xx are outcome-unknown.
        raise VideoProviderUnavailable(
            message,
            submit_outcome="unknown",
            allow_fallback=False,
        )

    @staticmethod
    def _json(response: httpx.Response) -> dict[str, Any]:
        try:
            body = response.json()
        except (json.JSONDecodeError, ValueError) as exc:
            raise VideoOutputInvalid(
                "Video provider returned non-JSON output.",
                submit_outcome="unknown",
                allow_fallback=False,
            ) from exc
        if not isinstance(body, dict):
            raise VideoOutputInvalid(
                "Video provider returned a non-object response.",
                submit_outcome="unknown",
                allow_fallback=False,
            )
        return body


def _kling_payload(
    spec: VideoModelSpec, request: VideoGenerationRequest
) -> tuple[str, dict[str, Any]]:
    options = {"external_task_id": request.idempotency_key}
    if spec.motion_control:
        first = request.first_frame_url
        motion = request.motion_video_url
        if not first or not motion:
            raise VideoInputUnsupported(
                "Motion control requires first_frame_url and motion_video_url."
            )
        contents: list[dict[str, Any]] = []
        if request.prompt:
            contents.append({"type": "prompt", "text": request.prompt})
        contents.append({"type": "image", "url": first})
        contents.append({"type": "video", "url": motion})
        return "/wand/kling/motion-control", {
            "model": request.model,
            "contents": contents,
            "settings": {
                "character_orientation": request.character_orientation,
                "audio": "off",
                "resolution": request.resolution,
            },
            "options": options,
        }

    has_references = bool(request.reference_image_urls or request.reference_video_url)
    if has_references:
        contents = [{"type": "prompt", "text": request.prompt}]
        if request.first_frame_url:
            contents.append({"type": "first_frame", "url": request.first_frame_url})
        if request.last_frame_url:
            contents.append({"type": "last_frame", "url": request.last_frame_url})
        for url in request.reference_image_urls:
            contents.append({"type": "refer_image", "url": url})
        if request.reference_video_url:
            contents.append({"type": "feature_video", "url": request.reference_video_url})
        return "/wand/kling/omni-video", {
            "model": request.model,
            "contents": contents,
            "settings": {
                "resolution": request.resolution,
                "aspect_ratio": request.aspect_ratio,
                "duration": request.duration_seconds,
            },
            "options": options,
        }

    if request.first_frame_url or request.last_frame_url:
        contents = [{"type": "prompt", "text": request.prompt}]
        if request.first_frame_url:
            contents.append({"type": "first_frame", "url": request.first_frame_url})
        if request.last_frame_url:
            contents.append({"type": "last_frame", "url": request.last_frame_url})
        return "/wand/kling/image-to-video", {
            "model": request.model,
            "contents": contents,
            "settings": {
                "resolution": request.resolution,
                "duration": request.duration_seconds,
            },
            "options": options,
        }

    settings: dict[str, Any] = {
        "resolution": request.resolution,
        "aspect_ratio": request.aspect_ratio,
        "duration": request.duration_seconds,
    }
    if spec.model_id == "kling-video-v3":
        if request.audio:
            settings["audio"] = "native"
        if request.multi_shot:
            settings["multi_shot"] = True
    return "/wand/kling/text-to-video", {
        "model": request.model,
        "prompt": request.prompt,
        "settings": settings,
        "options": options,
    }


def _minimax_payload(
    request: VideoGenerationRequest,
) -> tuple[str, dict[str, Any]]:
    content: list[dict[str, Any]] = [{"type": "text", "text": request.prompt}]
    if request.first_frame_url or request.last_frame_url:
        if request.first_frame_url:
            content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": request.first_frame_url},
                    "role": "first_frame",
                }
            )
        if request.last_frame_url:
            content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": request.last_frame_url},
                    "role": "last_frame",
                }
            )
        return "/wand/minimax-video-v2/generation", {
            "model": request.model,
            "content": content,
            "resolution": request.resolution,
            "duration": request.duration_seconds,
        }
    if request.reference_image_urls or request.reference_video_url:
        for url in request.reference_image_urls:
            content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": url},
                    "role": "reference_image",
                }
            )
        if request.reference_video_url:
            content.append(
                {
                    "type": "video_url",
                    "video_url": {"url": request.reference_video_url},
                    "role": "reference_video",
                }
            )
        return "/wand/minimax-video-v2/generation", {
            "model": request.model,
            "content": content,
            "resolution": request.resolution,
            "duration": request.duration_seconds,
            "ratio": request.aspect_ratio,
        }
    return "/wand/minimax-video-v2/generation", {
        "model": request.model,
        "content": content,
        "resolution": request.resolution,
        "duration": request.duration_seconds,
        "ratio": request.aspect_ratio,
    }


def _pixverse_payload(
    request: VideoGenerationRequest,
) -> tuple[str, dict[str, Any]]:
    if request.first_frame_url and request.last_frame_url:
        payload: dict[str, Any] = {
            "model": request.model,
            "prompt": request.prompt,
            "first_frame_img": request.first_frame_url,
            "last_frame_img": request.last_frame_url,
            "duration": request.duration_seconds,
            "quality": request.resolution,
            "generate_audio_switch": request.audio,
        }
        if request.seed is not None:
            payload["seed"] = request.seed
        return "/wand/pixverse/start-end-to-video", payload
    if request.first_frame_url:
        payload = {
            "model": request.model,
            "prompt": request.prompt,
            "img_id": request.first_frame_url,
            "duration": request.duration_seconds,
            "quality": request.resolution,
            "generate_audio_switch": request.audio,
        }
        if request.seed is not None:
            payload["seed"] = request.seed
        return "/wand/pixverse/image-to-video", payload
    if request.reference_image_urls:
        payload = {
            "model": request.model,
            "prompt": request.prompt,
            "image_references": [
                {"img_id": url, "type": "subject"} for url in request.reference_image_urls
            ],
            "aspect_ratio": request.aspect_ratio,
            "duration": request.duration_seconds,
            "quality": request.resolution,
            "generate_audio_switch": request.audio,
        }
        if request.seed is not None:
            payload["seed"] = request.seed
        return "/wand/pixverse/reference-to-video", payload
    payload = {
        "model": request.model,
        "prompt": request.prompt,
        "duration": request.duration_seconds,
        "quality": request.resolution,
        "aspect_ratio": request.aspect_ratio,
        "generate_audio_switch": request.audio,
    }
    if request.seed is not None:
        payload["seed"] = request.seed
    return "/wand/pixverse/text-to-video", payload


def _provider_message(response: httpx.Response) -> str:
    try:
        body = response.json()
    except (json.JSONDecodeError, ValueError):
        return f"Video provider returned HTTP {response.status_code}."
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict):
            message = error.get("message")
            if isinstance(message, str) and message:
                return message[:300]
        for key in ("Msg", "message", "ErrMsg"):
            value = body.get(key)
            if isinstance(value, str) and value:
                return value[:300]
    return f"Video provider returned HTTP {response.status_code}."


def _state(value: object) -> VideoTaskState:
    normalized = str(value or "").lower()
    if normalized in {"queued", "created", "queueing", "submitted", "pending"}:
        return VideoTaskState.QUEUED
    if normalized in {"running", "processing", "in_progress"}:
        return VideoTaskState.RUNNING
    if normalized in {"succeeded", "success", "completed", "complete"}:
        return VideoTaskState.SUCCEEDED
    if normalized in {"failed", "error"}:
        return VideoTaskState.FAILED
    if normalized in {"cancelled", "canceled"}:
        return VideoTaskState.CANCELLED
    return VideoTaskState.UNKNOWN


def _pixverse_state(value: object) -> VideoTaskState:
    if value == 1:
        return VideoTaskState.SUCCEEDED
    if value == 5:
        return VideoTaskState.RUNNING
    if value in (6, 8):
        return VideoTaskState.FAILED
    if value == 7:
        return VideoTaskState.FAILED
    return VideoTaskState.UNKNOWN


def _dict(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _first_dict(value: object) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                return item
    return {}


def _text(value: object) -> str | None:
    return str(value) if isinstance(value, (str, int)) and str(value) else None


def _first_url(value: object) -> str | None:
    if isinstance(value, str):
        return value if value.startswith(("http://", "https://")) else None
    if isinstance(value, dict):
        for key in ("video_url", "videoUrl", "url", "download_url"):
            found = _first_url(value.get(key))
            if found is not None:
                return found
        for key in (
            "creations",
            "videos",
            "result",
            "task_result",
            "output",
            "outputs",
            "content",
        ):
            found = _first_url(value.get(key))
            if found is not None:
                return found
    if isinstance(value, list):
        for item in value:
            found = _first_url(item)
            if found is not None:
                return found
    return None
