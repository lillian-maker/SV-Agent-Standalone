import asyncio
import base64
import binascii
import json
import logging
import re
from typing import Any, NoReturn
from urllib.parse import urlparse

import httpx

from app.adapters.connectors.ssrf import (
    SourceFetchBlocked,
    SourceTooManyRedirects,
    SsrfGuard,
    open_public_stream,
)
from app.adapters.providers.tencent_cloud import (
    TencentCloudCredentials,
    tencent_cloud_headers,
)
from app.domain.providers.credentials import parse_tencent_mps_secret
from app.domain.providers.errors import ProviderCredentialInvalid
from app.observability.logging import REDACTED, redact_text
from app.observability.metrics import METRICS_REGISTRY
from app.ports.tts_provider import (
    TtsInputUnsupported,
    TtsOutputInvalid,
    TtsProviderAccountNotReady,
    TtsProviderAuthError,
    TtsProviderRateLimited,
    TtsProviderUnavailable,
    TtsRequest,
    TtsResult,
)

_SERVICE = "mps"
_VERSION = "2019-06-12"
_MAX_AUDIO_BYTES = 20 * 1024 * 1024
LOGGER = logging.getLogger(__name__)
_AUDIO_STREAM_CHUNK_BYTES = 65536
_MIME_BY_FORMAT = {
    "mp3": "audio/mpeg",
    "wav": "audio/wav",
    "opus": "audio/ogg",
}


class TencentMpsTtsProvider:
    provider_label = "tencent_mps"

    def __init__(
        self,
        *,
        client: httpx.AsyncClient,
        base_url: str,
        secret: str,
        region: str | None = None,
        token: str | None = None,
        timeout_seconds: float = 180.0,
        max_audio_bytes: int = _MAX_AUDIO_BYTES,
        guard: SsrfGuard | None = None,
    ) -> None:
        self.client = client
        self.base_url = base_url.rstrip("/")
        self.secret = secret
        self.region = region
        self.token = token
        self.timeout_seconds = timeout_seconds
        self.max_audio_bytes = max_audio_bytes
        self.guard = guard or SsrfGuard()
        parsed = urlparse(self.base_url)
        self._host = parsed.netloc
        self._canonical_uri = parsed.path or "/"
        self._request_url = self.base_url + "/" if self._canonical_uri == "/" else self.base_url

    async def synthesize(self, request: TtsRequest) -> TtsResult:
        if not 0.7 <= request.speed <= 1.2:
            raise TtsInputUnsupported("Tencent MPS supports a speed between 0.7 and 1.2.")
        mime_type = _MIME_BY_FORMAT.get(request.response_format)
        if mime_type is None:
            raise TtsInputUnsupported("Tencent MPS supports mp3, wav and opus output.")
        ext_param = {
            "engine": "tts-l1",
            "synExt": {
                "model": request.model,
                "format": request.response_format,
                "sampleRate": 24000,
                "speed": request.speed,
            },
        }
        payload = {
            "Text": request.text,
            "VoiceId": request.voice,
            "ExtParam": json.dumps(
                ext_param,
                ensure_ascii=False,
                separators=(",", ":"),
            ),
        }
        response = await self._post("TextToSpeech", payload)
        audio = await self._audio_bytes(response)
        return TtsResult(
            model=request.model,
            audio=audio,
            mime_type=mime_type,
            duration_seconds=_duration_seconds(response.get("ExtInfo")),
        )

    async def describe_voices(
        self,
        *,
        voice_type: str = "system",
        page_size: int = 10,
    ) -> list[dict[str, Any]]:
        response = await self._post(
            "DescribeVoices",
            {"VoiceType": voice_type, "PageSize": page_size},
        )
        voices = response.get("Voices")
        if not isinstance(voices, list):
            return []
        return [voice for voice in voices if isinstance(voice, dict)]

    async def _post(self, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        secret_id, secret_key = self._credentials()
        body = json.dumps(
            payload,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        headers = self._headers(action, body, secret_id, secret_key)
        try:
            response = await self.client.post(
                self._request_url,
                content=body,
                headers=headers,
                timeout=httpx.Timeout(self.timeout_seconds, connect=10),
            )
        except httpx.TimeoutException as exc:
            raise TtsProviderUnavailable("Tencent MPS request timed out.") from exc
        except httpx.RequestError as exc:
            raise TtsProviderUnavailable("Tencent MPS request failed.") from exc
        if response.status_code >= 400:
            _raise_for_status(response)
        try:
            envelope = response.json()
        except (json.JSONDecodeError, ValueError) as exc:
            raise TtsOutputInvalid("Tencent MPS returned non-JSON output.") from exc
        if not isinstance(envelope, dict):
            raise TtsOutputInvalid("Tencent MPS returned an unexpected payload.")
        result = envelope.get("Response")
        if not isinstance(result, dict):
            raise TtsOutputInvalid("Tencent MPS returned no Response object.")
        error = result.get("Error")
        if isinstance(error, dict):
            _raise_provider_error(
                error.get("Code") if isinstance(error.get("Code"), str) else None,
                error.get("Message") if isinstance(error.get("Message"), str) else None,
            )
        error_code = result.get("ErrorCode")
        if (isinstance(error_code, int) and error_code != 0) or (
            isinstance(error_code, str) and error_code.strip() not in {"", "0"}
        ):
            message = result.get("Msg")
            _raise_error_code(
                error_code,
                message if isinstance(message, str) else None,
            )
        return result

    def _headers(
        self,
        action: str,
        body: bytes,
        secret_id: str,
        secret_key: str,
    ) -> dict[str, str]:
        return tencent_cloud_headers(
            credentials=TencentCloudCredentials(
                secret_id=secret_id,
                secret_key=secret_key,
                token=self.token,
            ),
            service=_SERVICE,
            host=self._host,
            action=action,
            payload=body,
            version=_VERSION,
            region=self.region,
            canonical_uri=self._canonical_uri,
        )

    def _credentials(self) -> tuple[str, str]:
        try:
            return parse_tencent_mps_secret(self.secret)
        except ProviderCredentialInvalid as exc:
            raise TtsProviderAuthError(
                "The Tencent MPS credential is invalid. Store it as SecretId:SecretKey.",
                submit_outcome="not_accepted",
            ) from exc

    async def _audio_bytes(self, response: dict[str, Any]) -> bytes:
        audio_data = response.get("AudioData")
        if isinstance(audio_data, str) and audio_data.strip():
            try:
                audio = base64.b64decode(audio_data, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise TtsOutputInvalid("Tencent MPS returned invalid base64 audio.") from exc
            return self._checked_audio(audio)

        audio_url = response.get("AudioUrl")
        if isinstance(audio_url, str) and audio_url.strip():
            content = bytearray()
            try:
                async with asyncio.timeout(self.timeout_seconds):
                    async with open_public_stream(
                        self.client,
                        self.guard,
                        audio_url.strip(),
                        max_redirects=3,
                        timeout=httpx.Timeout(self.timeout_seconds, connect=10),
                    ) as (download, _validated):
                        if download.status_code >= 400:
                            raise TtsProviderUnavailable(
                                f"Downloading Tencent MPS audio returned HTTP {download.status_code}."
                            )
                        async for chunk in download.aiter_bytes(
                            chunk_size=_AUDIO_STREAM_CHUNK_BYTES
                        ):
                            content.extend(chunk)
                            if len(content) > self.max_audio_bytes:
                                raise TtsOutputInvalid("Tencent MPS audio exceeded the size limit.")
            except (SourceFetchBlocked, SourceTooManyRedirects) as exc:
                raise TtsOutputInvalid(f"Tencent MPS audio URL blocked: {exc}") from exc
            except (TimeoutError, httpx.TimeoutException) as exc:
                raise TtsProviderUnavailable("Downloading Tencent MPS audio timed out.") from exc
            except httpx.RequestError as exc:
                raise TtsProviderUnavailable("Downloading Tencent MPS audio failed.") from exc
            return self._checked_audio(bytes(content))

        raise TtsOutputInvalid("Tencent MPS returned neither AudioData nor AudioUrl.")

    def _checked_audio(self, audio: bytes) -> bytes:
        if not audio:
            raise TtsOutputInvalid("Tencent MPS returned empty audio.")
        if len(audio) > self.max_audio_bytes:
            raise TtsOutputInvalid("Tencent MPS audio exceeded the size limit.")
        return audio


def _duration_seconds(value: object) -> float | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        payload = json.loads(value)
    except (json.JSONDecodeError, ValueError) as exc:
        LOGGER.debug("Ignoring malformed Tencent MPS duration JSON", extra={"error": type(exc).__name__})
        return None
    if not isinstance(payload, dict):
        return None
    duration = payload.get("duration")
    if duration is None:
        return None
    try:
        return float(duration)
    except (TypeError, ValueError) as exc:
        LOGGER.debug("Ignoring non-numeric Tencent MPS duration", extra={"error": type(exc).__name__})
        return None


_TENCENT_ACCOUNT_ID_RE = re.compile(r"(?<!\d)\d{8,15}(?!\d)")
_MPS_CODE_105_RE = re.compile(r"\bcode\s*:\s*105\b", re.IGNORECASE)

# Official Tencent Cloud MPS SDK (tencentcloud/mps/v20190612/errorcodes.py)
# and Tencent Cloud API 3.0 common service-not-activated / arrears codes.
_MPS_ACCOUNT_NOT_READY_CODES: frozenset[str] = frozenset(
    {
        "failedoperation.invalidmpsuser",
        "failedoperation.invaliduser",
        "failedoperation.userarrears",
        "failedoperation.appidoverdue",
        "failedoperation.cosstatusinavlid",
        "failedoperation.cosstatusinvalid",
        "failedoperation.arrearserror",
        "failedoperation.unopenerror",
        "failedoperation.serviceunopened",
        "failedoperation.balanceinsufficient",
        "resourceunavailable.noavailableaccount",
        "resourceunavailable.servicenotopened",
        "resourceunavailable.servicenotactivated",
        "resourceunavailable.notopened",
        "resourceunavailable.notready",
        "resourceunavailable.lowbalance",
        "resourceunavailable.balanceinsufficient",
        "resourceunavailable.indebt",
        "resourceunavailable.accountfrozen",
        "resourceinsufficient",
        "resourcenotfound.servicenotexist",
    }
)
_MPS_ACCOUNT_NOT_READY_CODE_TOKENS: tuple[str, ...] = (
    "insufficient",
    "balance",
    "arrears",
    "overdue",
    "invalidmpsuser",
    "noavailableaccount",
    "servicenotexist",
    "servicenotopen",
    "servicenotactivated",
    "unopen",
    "indebt",
    "accountfrozen",
)
_MPS_ACCOUNT_NOT_READY_MSG_MARKERS: tuple[str, ...] = (
    "get mps id failed",
    "insufficient",
    "balance",
    "quota",
    "arrears",
    "overdue",
    "not activated",
    "not open",
    "service not exist",
    "postpaid",
    "invalid mps user",
    "invalidmpsuser",
    "userarrears",
    "appidoverdue",
    "noavailableaccount",
    "未开通",
    "欠费",
    "余额不足",
    "已停服",
)


def _redact_mps_detail(detail: str) -> str:
    return _TENCENT_ACCOUNT_ID_RE.sub(REDACTED, redact_text(detail))


def _is_mps_account_not_ready_message(message: str | None) -> bool:
    if not message:
        return False
    normalized = message.lower()
    if _MPS_CODE_105_RE.search(normalized):
        return True
    return any(marker in normalized for marker in _MPS_ACCOUNT_NOT_READY_MSG_MARKERS)


def _is_mps_account_not_ready_error(code: str | None, message: str | None) -> bool:
    normalized_code = (code or "").strip().lower()
    if normalized_code in _MPS_ACCOUNT_NOT_READY_CODES:
        return True
    if any(token in normalized_code for token in _MPS_ACCOUNT_NOT_READY_CODE_TOKENS):
        return True
    return _is_mps_account_not_ready_message(message)


def _raise_account_not_ready(
    detail: str,
    *,
    status_code: int,
    provider_error_code: str | None = None,
) -> NoReturn:
    redacted = _redact_mps_detail(detail)
    LOGGER.error(
        "upstream provider account not ready",
        extra={
            "event": "provider_account_not_ready",
            "provider": "tencent_mps",
            "operation": "tts",
            "error_code": "PROVIDER_ACCOUNT_NOT_READY",
            "status_code": status_code,
            "provider_error_code": provider_error_code,
            "raw_error": redacted,
        },
    )
    METRICS_REGISTRY.inc_provider_account_not_ready(
        provider="tencent_mps",
        operation="tts",
    )
    raise TtsProviderAccountNotReady(
        redacted,
        submit_outcome="not_accepted",
        allow_fallback=False,
    )


def _raise_error_code(error_code: object, message: str | None) -> NoReturn:
    detail = message or f"Tencent MPS returned error {error_code}."
    normalized = detail.lower()
    if "rate limit" in normalized or "rpm" in normalized or "throttl" in normalized:
        raise TtsProviderRateLimited(detail, submit_outcome="not_accepted")
    if str(error_code).strip() == "105" or _is_mps_account_not_ready_message(detail):
        _raise_account_not_ready(
            detail,
            status_code=200,
            provider_error_code=str(error_code),
        )
    if (
        "invalid params" in normalized
        or "not have model" in normalized
        or "invalid parameter" in normalized
    ):
        raise TtsInputUnsupported(detail, submit_outcome="not_accepted")
    raise TtsProviderUnavailable(detail, submit_outcome="unknown")


def _raise_for_status(response: httpx.Response) -> NoReturn:
    message = _provider_message(response)
    if response.status_code == 429:
        raise TtsProviderRateLimited(message, submit_outcome="not_accepted")
    if response.status_code == 402:
        _raise_account_not_ready(
            message,
            status_code=402,
            provider_error_code=None,
        )
    if response.status_code in (400, 422):
        raise TtsInputUnsupported(message, submit_outcome="not_accepted")
    if response.status_code in (401, 403):
        raise TtsProviderAuthError(
            "Tencent MPS authentication failed.",
            submit_outcome="not_accepted",
        )
    raise TtsProviderUnavailable(message, submit_outcome="unknown")


def _raise_provider_error(code: str | None, message: str | None) -> NoReturn:
    detail = message or code or "Tencent MPS rejected the request."
    normalized = (code or "").lower()
    if "requestlimit" in normalized or "throttl" in normalized:
        raise TtsProviderRateLimited(detail, submit_outcome="not_accepted")
    if "auth" in normalized or "unauthorized" in normalized or "forbidden" in normalized:
        raise TtsProviderAuthError(
            "Tencent MPS authentication failed.",
            submit_outcome="not_accepted",
        )
    if _is_mps_account_not_ready_error(code, message):
        _raise_account_not_ready(
            detail,
            status_code=200,
            provider_error_code=code,
        )
    if "invalidparameter" in normalized or "missingparameter" in normalized:
        raise TtsInputUnsupported(detail, submit_outcome="not_accepted")
    raise TtsProviderUnavailable(detail, submit_outcome="unknown")


def _provider_message(response: httpx.Response) -> str:
    try:
        body = response.json()
    except (json.JSONDecodeError, ValueError):
        return f"Tencent MPS returned HTTP {response.status_code}."
    if isinstance(body, dict):
        envelope = body.get("Response")
        if isinstance(envelope, dict):
            error = envelope.get("Error")
            if isinstance(error, dict):
                message = error.get("Message")
                if isinstance(message, str) and message:
                    return message[:300]
            message = envelope.get("Msg")
            if isinstance(message, str) and message:
                return message[:300]
        for key in ("message", "Msg", "ErrMsg"):
            value = body.get(key)
            if isinstance(value, str) and value:
                return value[:300]
    return f"Tencent MPS returned HTTP {response.status_code}."
