import asyncio
import json
import logging
import re
from typing import Any, NoReturn
from urllib.parse import urlparse

import httpx

from app.adapters.providers.tencent_cloud import (
    TencentCloudCredentials,
    tencent_cloud_headers,
)
from app.domain.providers.credentials import parse_tencent_vod_aigc_secret
from app.domain.providers.errors import ProviderCredentialInvalid
from app.observability.logging import REDACTED, redact_text
from app.observability.metrics import METRICS_REGISTRY
from app.ports.image_provider import (
    ImageGenerationItem,
    ImageGenerationRequest,
    ImageGenerationResult,
    ImageInputUnsupported,
    ImageOutputInvalid,
    ImageProviderAccountNotReady,
    ImageProviderAuthError,
    ImageProviderNetworkError,
    ImageProviderRateLimited,
    ImageProviderUnavailable,
    ImageSubmission,
)

LOGGER = logging.getLogger(__name__)
_TENCENT_ACCOUNT_ID_RE = re.compile(r"(?<!\d)\d{8,15}(?!\d)")

# Official Tencent Cloud VOD SDK (tencentcloud/vod/v20180717/errorcodes.py)
# and Tencent Cloud API 3.0 common service-not-activated / arrears codes.
_VOD_EXCLUDED_RESOURCE_CODES: frozenset[str] = frozenset(
    {
        "resourceunavailable.masterplaylist",
    }
)
_VOD_ACCOUNT_NOT_READY_CODES: frozenset[str] = frozenset(
    {
        "failedoperation.invalidvoduser",
        "failedoperation.invalidaccount",
        "failedoperation.userstatusinavlid",
        "failedoperation.userstatusinvalid",
        "failedoperation.noprivileges",
        "failedoperation.userarrears",
        "failedoperation.appidoverdue",
        "failedoperation.arrearserror",
        "failedoperation.unopenerror",
        "failedoperation.serviceunopened",
        "failedoperation.balanceinsufficient",
        "resourcenotfound.servicenotexist",
        "resourceinsufficient",
        "resourceunavailable",
        "resourceunavailable.noavailableaccount",
        "resourceunavailable.servicenotopened",
        "resourceunavailable.servicenotactivated",
        "resourceunavailable.notopened",
        "resourceunavailable.notready",
        "resourceunavailable.lowbalance",
        "resourceunavailable.balanceinsufficient",
        "resourceunavailable.indebt",
        "resourceunavailable.accountfrozen",
        "limitexceeded.quota",
    }
)
_VOD_ACCOUNT_NOT_READY_CODE_TOKENS: tuple[str, ...] = (
    "insufficient",
    "balance",
    "arrears",
    "overdue",
    "quota",
    "invalidvoduser",
    "invalidaccount",
    "userstatusinavlid",
    "userstatusinvalid",
    "servicenotexist",
    "servicenotopen",
    "servicenotactivated",
    "unopen",
    "indebt",
    "accountfrozen",
)
_VOD_ACCOUNT_NOT_READY_MSG_MARKERS: tuple[str, ...] = (
    "余额不足",
    "欠费",
    "未开通",
    "已停服",
    "没有开通",
    "insufficient balance",
    "account overdue",
    "service not activated",
    "not activated",
    "postpaid",
)

_SERVICE = "vod"
_VERSION = "2018-07-17"
_SUPPORTED_MODEL_NAMES = {"OG", "GG", "Hunyuan", "Vidu", "Kling", "Mingmou"}
_SIZE_PATTERN = re.compile(r"\s*(\d+)\s*[xX]\s*(\d+)\s*")
_ASPECT_CANDIDATES = (
    (1, 1),
    (9, 16),
    (16, 9),
    (3, 4),
    (4, 3),
    (2, 3),
    (3, 2),
    (21, 9),
    (9, 21),
    (4, 5),
    (5, 4),
    (1, 4),
    (4, 1),
    (1, 8),
    (8, 1),
)


class TencentVodAigcImageProvider:
    provider_label = "tencent_vod_aigc"

    def __init__(
        self,
        *,
        client: httpx.AsyncClient,
        base_url: str,
        secret: str,
        poll_interval_seconds: float = 5.0,
        max_polls: int = 120,
        timeout_seconds: float = 180.0,
    ) -> None:
        self.client = client
        self.base_url = base_url.rstrip("/")
        self.secret = secret
        self.poll_interval_seconds = poll_interval_seconds
        self.max_polls = max_polls
        self.timeout_seconds = timeout_seconds
        parsed = urlparse(self.base_url)
        self._host = parsed.netloc
        self._canonical_uri = parsed.path or "/"
        self._request_url = self.base_url + "/" if self._canonical_uri == "/" else self.base_url

    async def generate(self, request: ImageGenerationRequest) -> ImageGenerationResult:
        submission = await self.submit(request)
        return await self.complete(submission, request)

    async def submit(self, request: ImageGenerationRequest) -> ImageSubmission:
        sub_app_id, secret_id, secret_key = self._credentials()
        model_name, model_version = _parse_model(request.model)
        payload: dict[str, Any] = {
            "SubAppId": sub_app_id,
            "ModelName": model_name,
            "ModelVersion": model_version,
            "Prompt": request.prompt,
            "OutputConfig": _output_config(request),
        }
        if request.reference_images:
            payload["FileInfos"] = _file_infos(request.reference_images)
        if request.seed is not None:
            payload["Seed"] = request.seed
        if request.idempotency_key:
            payload["SessionId"] = request.idempotency_key[:50]
        created = await self._post(
            "CreateAigcImageTask",
            payload,
            secret_id,
            secret_key,
        )
        task_id = created.get("TaskId")
        if not isinstance(task_id, str) or not task_id:
            raise ImageOutputInvalid("Tencent VOD AIGC returned no task id.")
        return ImageSubmission(
            provider=self.provider_label,
            model=request.model,
            task_id=task_id,
        )

    async def poll_once(
        self,
        submission: ImageSubmission,
        _request: ImageGenerationRequest,
    ) -> ImageGenerationResult | None:
        sub_app_id, secret_id, secret_key = self._credentials()
        detail = await self._post(
            "DescribeTaskDetail",
            {"SubAppId": sub_app_id, "TaskId": submission.task_id},
            secret_id,
            secret_key,
        )
        status = detail.get("Status")
        if status == "FINISH":
            task = detail.get("AigcImageTask")
            if not isinstance(task, dict):
                raise ImageOutputInvalid("Tencent VOD AIGC finished without an image task.")
            _raise_task_error(task)
            return _result(submission.model, submission.task_id, task)
        if status == "ABORTED":
            raise ImageProviderUnavailable("Tencent VOD AIGC task was aborted.")
        if status not in {"WAITING", "PROCESSING"}:
            raise ImageOutputInvalid(f"Tencent VOD AIGC returned status {status!r}.")
        return None

    async def complete(
        self,
        submission: ImageSubmission,
        _request: ImageGenerationRequest,
    ) -> ImageGenerationResult:
        sub_app_id, secret_id, secret_key = self._credentials()
        task = await self._wait_for_task(
            submission.task_id,
            sub_app_id,
            secret_id,
            secret_key,
        )
        return _result(submission.model, submission.task_id, task)

    async def _wait_for_task(
        self,
        task_id: str,
        sub_app_id: int,
        secret_id: str,
        secret_key: str,
    ) -> dict[str, Any]:
        transient_errors = 0
        for attempt in range(self.max_polls):
            try:
                detail = await self._post(
                    "DescribeTaskDetail",
                    {"SubAppId": sub_app_id, "TaskId": task_id},
                    secret_id,
                    secret_key,
                )
            except ImageProviderNetworkError:
                transient_errors += 1
                if transient_errors >= 3:
                    raise
                if attempt + 1 < self.max_polls:
                    await asyncio.sleep(
                        min(
                            self.poll_interval_seconds * (2**transient_errors),
                            10,
                        )
                    )
                continue
            transient_errors = 0
            status = detail.get("Status")
            if status == "FINISH":
                task = detail.get("AigcImageTask")
                if not isinstance(task, dict):
                    raise ImageOutputInvalid("Tencent VOD AIGC finished without an image task.")
                _raise_task_error(task)
                return task
            if status == "ABORTED":
                raise ImageProviderUnavailable("Tencent VOD AIGC task was aborted.")
            if status not in {"WAITING", "PROCESSING"}:
                raise ImageOutputInvalid(f"Tencent VOD AIGC returned status {status!r}.")
            if attempt + 1 < self.max_polls:
                await asyncio.sleep(self.poll_interval_seconds)
        raise ImageProviderUnavailable("Tencent VOD AIGC task timed out.")

    async def _post(
        self,
        action: str,
        payload: dict[str, Any],
        secret_id: str,
        secret_key: str,
    ) -> dict[str, Any]:
        body = json.dumps(
            payload,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        headers = tencent_cloud_headers(
            credentials=TencentCloudCredentials(
                secret_id=secret_id,
                secret_key=secret_key,
            ),
            service=_SERVICE,
            host=self._host,
            action=action,
            payload=body,
            version=_VERSION,
            canonical_uri=self._canonical_uri,
        )
        try:
            response = await self.client.post(
                self._request_url,
                content=body,
                headers=headers,
                timeout=httpx.Timeout(self.timeout_seconds, connect=10),
            )
        except httpx.TimeoutException as exc:
            raise ImageProviderNetworkError("Tencent VOD AIGC request timed out.") from exc
        except httpx.RequestError as exc:
            raise ImageProviderNetworkError("Tencent VOD AIGC request failed.") from exc
        if response.status_code >= 400:
            _raise_for_status(response)
        try:
            envelope = response.json()
        except (json.JSONDecodeError, ValueError) as exc:
            raise ImageOutputInvalid("Tencent VOD AIGC returned non-JSON output.") from exc
        if not isinstance(envelope, dict):
            raise ImageOutputInvalid("Tencent VOD AIGC returned an unexpected payload.")
        result = envelope.get("Response")
        if not isinstance(result, dict):
            raise ImageOutputInvalid("Tencent VOD AIGC returned no Response object.")
        error = result.get("Error")
        if isinstance(error, dict):
            _raise_provider_error(
                error.get("Code") if isinstance(error.get("Code"), str) else None,
                error.get("Message") if isinstance(error.get("Message"), str) else None,
            )
        return result

    def _credentials(self) -> tuple[int, str, str]:
        try:
            return parse_tencent_vod_aigc_secret(self.secret)
        except ProviderCredentialInvalid as exc:
            raise ImageProviderAuthError(
                "The Tencent VOD AIGC credential is invalid. "
                "Store it as SubAppId:SecretId:SecretKey.",
                submit_outcome="not_accepted",
            ) from exc


def _parse_model(value: str) -> tuple[str, str]:
    candidate = value.strip()
    for separator in (":", "/", "|"):
        if separator in candidate:
            model_name, model_version = candidate.split(separator, 1)
            if model_name.strip() in _SUPPORTED_MODEL_NAMES and model_version.strip():
                return model_name.strip(), model_version.strip()
    raise ImageInputUnsupported(
        "Tencent VOD AIGC model must be ModelName:ModelVersion, for example OG:image2_high."
    )


def _output_config(request: ImageGenerationRequest) -> dict[str, Any]:
    model_name, model_version = _parse_model(request.model)
    resolution, aspect_ratio = _resolution_and_aspect(request.size)
    config: dict[str, Any] = {
        "StorageMode": "Temporary",
        "OutputImageCount": request.n,
        "OutputFormat": "png",
        "InputComplianceCheck": "Enabled",
        "OutputComplianceCheck": "Enabled",
        "LogoAdd": "Disabled",
    }
    if model_name == "Hunyuan":
        # Hunyuan 3.0 rejects Resolution/AspectRatio and uses ExtInfo instead.
        return config
    if model_name == "Kling":
        resolution = resolution.lower()
        if model_version in {"2.1", "3.0"} and resolution == "4k":
            resolution = "2k"
    elif model_name == "Vidu":
        resolution = {"1K": "1080p", "2K": "2K", "4K": "4K"}[resolution]
    config["Resolution"] = resolution
    config["AspectRatio"] = aspect_ratio
    return config


def _resolution_and_aspect(size: str) -> tuple[str, str]:
    match = _SIZE_PATTERN.fullmatch(size)
    if match is None:
        return "1K", "1:1"
    width, height = int(match.group(1)), int(match.group(2))
    if width <= 0 or height <= 0:
        return "1K", "1:1"
    ratio = width / height
    aspect_width, aspect_height = min(
        _ASPECT_CANDIDATES,
        key=lambda candidate: abs(ratio - candidate[0] / candidate[1]),
    )
    long_edge = max(width, height)
    if long_edge >= 3000:
        resolution = "4K"
    elif long_edge >= 1500:
        resolution = "2K"
    else:
        resolution = "1K"
    return resolution, f"{aspect_width}:{aspect_height}"


def _file_infos(images: tuple[str, ...]) -> list[dict[str, str]]:
    infos: list[dict[str, str]] = []
    for image in images:
        candidate = image.strip()
        if not candidate:
            continue
        if candidate.startswith("data:"):
            header, separator, data = candidate.partition(",")
            if not separator or "base64" not in header:
                raise ImageInputUnsupported(
                    "Reference images must be HTTP URLs or base64 data URIs."
                )
            infos.append({"Type": "Base64", "Base64": data})
        elif candidate.startswith(("http://", "https://")):
            infos.append({"Type": "Url", "Url": candidate})
        else:
            infos.append({"Type": "Base64", "Base64": candidate})
    return infos


def _result(
    model: str,
    task_id: str,
    task: dict[str, Any],
) -> ImageGenerationResult:
    output = task.get("Output")
    if not isinstance(output, dict):
        raise ImageOutputInvalid("Tencent VOD AIGC returned no image output.")
    file_infos = output.get("FileInfos")
    if not isinstance(file_infos, list):
        raise ImageOutputInvalid("Tencent VOD AIGC returned no image files.")
    images: list[ImageGenerationItem] = []
    for info in file_infos:
        if not isinstance(info, dict):
            continue
        file_url = info.get("FileUrl")
        if isinstance(file_url, str) and file_url:
            images.append(ImageGenerationItem(url=file_url))
    if not images:
        raise ImageOutputInvalid("Tencent VOD AIGC returned no usable image.")
    return ImageGenerationResult(
        model=model,
        images=images,
        provider_task_id=task_id,
    )


def _raise_task_error(task: dict[str, Any]) -> None:
    error_code = task.get("ErrCode")
    error_ext = task.get("ErrCodeExt")
    if not error_ext and not (isinstance(error_code, int) and error_code != 0):
        return
    message = task.get("Message")
    _raise_task_error_code(
        error_ext if isinstance(error_ext, str) and error_ext else None,
        message if isinstance(message, str) and message else None,
    )


def _redact_vod_detail(detail: str) -> str:
    return _TENCENT_ACCOUNT_ID_RE.sub(REDACTED, redact_text(detail))


def _is_vod_account_not_ready(code: str | None, message: str | None) -> bool:
    normalized_code = (code or "").strip().lower()
    if normalized_code in _VOD_EXCLUDED_RESOURCE_CODES:
        return False
    if normalized_code in _VOD_ACCOUNT_NOT_READY_CODES:
        return True
    if any(token in normalized_code for token in _VOD_ACCOUNT_NOT_READY_CODE_TOKENS):
        return True
    if normalized_code.startswith("resourceunavailable."):
        return True
    if message:
        normalized_msg = message.lower()
        if any(marker in normalized_msg for marker in _VOD_ACCOUNT_NOT_READY_MSG_MARKERS):
            return True
    return False


def _raise_account_not_ready(
    detail: str,
    *,
    status_code: int,
    provider_error_code: str | None = None,
) -> NoReturn:
    redacted = _redact_vod_detail(detail)
    LOGGER.error(
        "upstream provider account not ready",
        extra={
            "event": "provider_account_not_ready",
            "provider": "tencent_vod_aigc",
            "operation": "image",
            "error_code": "PROVIDER_ACCOUNT_NOT_READY",
            "status_code": status_code,
            "provider_error_code": provider_error_code,
            "raw_error": redacted,
        },
    )
    METRICS_REGISTRY.inc_provider_account_not_ready(
        provider="tencent_vod_aigc",
        operation="image",
    )
    raise ImageProviderAccountNotReady(
        redacted,
        submit_outcome="not_accepted",
        allow_fallback=False,
    )


def _raise_task_error_code(code: str | None, message: str | None) -> NoReturn:
    normalized = (code or "").lower()
    detail = message or code or "Tencent VOD AIGC task failed."
    if "requestlimit" in normalized or "throttl" in normalized:
        raise ImageProviderRateLimited(detail)
    if _is_vod_account_not_ready(code, message):
        _raise_account_not_ready(
            detail,
            status_code=200,
            provider_error_code=code,
        )
    if (
        "resource" in normalized
        or "invalidparameter" in normalized
        or "contentmoderation" in normalized
        or "violation" in normalized
        or "mediaformat" in normalized
    ):
        raise ImageInputUnsupported(detail, submit_outcome="not_accepted")
    if "modelgeneratefailed" in normalized or "output" in normalized:
        raise ImageOutputInvalid(detail)
    raise ImageProviderUnavailable(detail)


def _raise_for_status(response: httpx.Response) -> NoReturn:
    message = _provider_message(response)
    if response.status_code == 429:
        raise ImageProviderRateLimited(message, submit_outcome="not_accepted")
    if response.status_code == 402:
        _raise_account_not_ready(
            message,
            status_code=402,
            provider_error_code=None,
        )
    if response.status_code in (400, 422):
        raise ImageInputUnsupported(message, submit_outcome="not_accepted")
    if response.status_code in (401, 403):
        raise ImageProviderAuthError(
            "Tencent VOD AIGC authentication failed.",
            submit_outcome="not_accepted",
        )
    raise ImageProviderUnavailable(message, submit_outcome="unknown")


def _raise_provider_error(code: str | None, message: str | None) -> NoReturn:
    normalized = (code or "").lower()
    detail = message or code or "Tencent VOD AIGC rejected the request."
    if "requestlimit" in normalized or "throttl" in normalized:
        raise ImageProviderRateLimited(detail, submit_outcome="not_accepted")
    if "auth" in normalized or "unauthorized" in normalized or "forbidden" in normalized:
        raise ImageProviderAuthError(
            "Tencent VOD AIGC authentication failed.",
            submit_outcome="not_accepted",
        )
    if _is_vod_account_not_ready(code, message):
        _raise_account_not_ready(
            detail,
            status_code=200,
            provider_error_code=code,
        )
    if (
        "resource" in normalized
        or "invalidparameter" in normalized
        or "missingparameter" in normalized
    ):
        raise ImageInputUnsupported(detail, submit_outcome="not_accepted")
    raise ImageProviderUnavailable(detail, submit_outcome="unknown")


def _provider_message(response: httpx.Response) -> str:
    try:
        body = response.json()
    except (json.JSONDecodeError, ValueError):
        return f"Tencent VOD AIGC returned HTTP {response.status_code}."
    if isinstance(body, dict):
        envelope = body.get("Response")
        if isinstance(envelope, dict):
            error = envelope.get("Error")
            if isinstance(error, dict):
                message = error.get("Message")
                if isinstance(message, str) and message:
                    return message[:300]
        for key in ("message", "Msg", "ErrMsg"):
            value = body.get(key)
            if isinstance(value, str) and value:
                return value[:300]
    return f"Tencent VOD AIGC returned HTTP {response.status_code}."
