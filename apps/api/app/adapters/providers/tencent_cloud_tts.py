"""Tencent Cloud TextToVoice (English TTS) adapter and default fake fallback (W6-I3).

References (verified HTTP 200 in W6-Q1 v1.2 §3.5.2):
- API: https://cloud.tencent.com/document/product/1073/37995 (``TextToVoice``, service ``tts``, version ``2019-08-23``)
- Voices: https://cloud.tencent.com/document/product/1073/92668
  - ``501009`` WeWinny (foreign female, 24 kHz)
  - ``501008`` WeJames (foreign male, 24 kHz)
  - ``101050`` WeJack (English male, 16 kHz)

Reuses ``tencent_cloud_headers`` and ``parse_tencent_mps_secret`` so zero duplicate TC3 signing
logic exists in the repository. Default configuration keeps ``REM_ENGLISH_TTS_PROVIDER=fake`` so
no paid API call occurs until the owner explicitly enables it.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import io
import json
import logging
import math
import struct
import wave
from typing import Any, NoReturn
from urllib.parse import urlparse
from uuid import uuid4

import httpx

from app.adapters.providers.tencent_cloud import (
    TencentCloudCredentials,
    tencent_cloud_headers,
)
from app.domain.providers.credentials import parse_tencent_mps_secret
from app.domain.providers.errors import ProviderCredentialInvalid
from app.domain.video.shots import estimate_voiceover_duration_seconds
from app.observability.logging import redact_text
from app.ports.tts_provider import (
    TtsInputUnsupported,
    TtsOutputInvalid,
    TtsProvider,
    TtsProviderAccountNotReady,
    TtsProviderAuthError,
    TtsProviderRateLimited,
    TtsProviderUnavailable,
    TtsRequest,
    TtsResult,
)

LOGGER = logging.getLogger(__name__)

_SERVICE = "tts"
_ACTION = "TextToVoice"
_VERSION = "2019-08-23"
_DEFAULT_BASE_URL = "https://tts.tencentcloudapi.com"
_DEFAULT_REGION = "ap-guangzhou"
_MAX_AUDIO_BYTES = 20 * 1024 * 1024

# Billing-tier model IDs matched in app/domain/billing/synthetic_price_cards.json
# Source: https://cloud.tencent.com/document/product/1073/34112
TENCENT_TTS_LLM_MODEL = "tencent-tts-llm-v1"
TENCENT_TTS_PREMIUM_MODEL = "tencent-tts-premium-v1"

# Official voice ID -> (display_name, recommended_sample_rate_hz)
SUPPORTED_ENGLISH_VOICES: dict[int, tuple[str, int]] = {
    501009: ("WeWinny", 24000),
    501008: ("WeJames", 24000),
    101050: ("WeJack", 16000),
}
_VOICE_MODEL_BY_ID: dict[int, str] = {
    501009: TENCENT_TTS_LLM_MODEL,
    501008: TENCENT_TTS_LLM_MODEL,
    101050: TENCENT_TTS_PREMIUM_MODEL,
}
_VOICE_ALIAS_TO_ID: dict[str, int] = {
    str(voice_id): voice_id for voice_id in SUPPORTED_ENGLISH_VOICES
}
_VOICE_ALIAS_TO_ID.update(
    {name.lower(): voice_id for voice_id, (name, _sr) in SUPPORTED_ENGLISH_VOICES.items()}
)

_MIME_BY_CODEC: dict[str, str] = {
    "mp3": "audio/mpeg",
    "wav": "audio/wav",
}

_ACCOUNT_NOT_READY_MARKERS: tuple[str, ...] = (
    "insufficient",
    "balance",
    "arrears",
    "overdue",
    "notopen",
    "notactivated",
    "servicenotexist",
    "unopen",
    "欠费",
    "余额不足",
    "未开通",
)


def resolve_english_voice(raw_voice: str) -> tuple[int, str, int]:
    """Resolve voice ID or display alias into ``(voice_type_id, name, sample_rate_hz)``."""
    cleaned = (raw_voice or "").strip()
    voice_id = _VOICE_ALIAS_TO_ID.get(cleaned) or _VOICE_ALIAS_TO_ID.get(cleaned.lower())
    if voice_id is None:
        allowed = ", ".join(
            f"{vid} ({name})" for vid, (name, _sr) in sorted(SUPPORTED_ENGLISH_VOICES.items())
        )
        raise TtsInputUnsupported(
            f"Unsupported Tencent Cloud English TTS voice {raw_voice!r}. Supported: {allowed}."
        )
    name, sample_rate = SUPPORTED_ENGLISH_VOICES[voice_id]
    return voice_id, name, sample_rate


def resolve_english_tts_model(raw_voice: str) -> str:
    """Map English voice ID/alias to its billing-tier model identifier."""
    voice_id, _name, _sr = resolve_english_voice(raw_voice)
    return _VOICE_MODEL_BY_ID.get(voice_id, TENCENT_TTS_LLM_MODEL)


def _map_speed_to_tencent_scale(speed: float) -> float:
    """Map TtsRequest speed (0.5..2.0, neutral 1.0) onto Tencent TextToVoice Speed (-2.0..2.0)."""
    if speed <= 1.0:
        mapped = (speed - 1.0) * 4.0  # 0.5 -> -2.0, 1.0 -> 0.0
    else:
        mapped = (speed - 1.0) * 2.0  # 1.0 -> 0.0, 2.0 -> 2.0
    return round(max(-2.0, min(2.0, mapped)), 2)


def _primary_language_code(locale: str) -> int:
    return 2 if (locale or "").strip().lower().startswith("en") else 1


class TencentCloudTtsProvider(TtsProvider):
    """Tencent Cloud ``tts.tencentcloudapi.com`` ``TextToVoice`` adapter implementing ``TtsProvider``."""

    provider_label = "tencent_cloud_tts"
    default_model = TENCENT_TTS_LLM_MODEL
    is_fake = False

    def model_for_voice(self, raw_voice: str) -> str:
        return resolve_english_tts_model(raw_voice)

    def __init__(
        self,
        *,
        client: httpx.AsyncClient,
        base_url: str = _DEFAULT_BASE_URL,
        secret: str,
        region: str = _DEFAULT_REGION,
        token: str | None = None,
        sample_rate: int | None = None,
        timeout_seconds: float = 60.0,
        max_audio_bytes: int = _MAX_AUDIO_BYTES,
    ) -> None:
        self.client = client
        self.base_url = base_url.rstrip("/")
        self.secret = secret
        self.region = region
        self.token = token
        self.sample_rate = sample_rate
        self.timeout_seconds = timeout_seconds
        self.max_audio_bytes = max_audio_bytes
        parsed = urlparse(self.base_url)
        self._host = parsed.netloc
        self._canonical_uri = parsed.path or "/"
        self._request_url = self.base_url + "/" if self._canonical_uri == "/" else self.base_url

    async def synthesize(self, request: TtsRequest) -> TtsResult:
        voice_id, _voice_name, recommended_sr = resolve_english_voice(request.voice)
        mime_type = _MIME_BY_CODEC.get(request.response_format)
        if mime_type is None:
            raise TtsInputUnsupported("Tencent Cloud TextToVoice supports mp3 and wav output.")
        eff_sample_rate = (
            recommended_sr
            if self.sample_rate is None or voice_id == 101050
            else int(self.sample_rate)
        )
        session_id = uuid4().hex
        payload: dict[str, Any] = {
            "Text": request.text,
            "SessionId": session_id,
            "VoiceType": voice_id,
            "PrimaryLanguage": _primary_language_code(request.language),
            "SampleRate": eff_sample_rate,
            "Codec": request.response_format,
            "Speed": _map_speed_to_tencent_scale(request.speed),
            "Volume": 0.0,
            "ModelType": 1,
        }
        response = await self._post(payload)
        audio_b64 = response.get("Audio")
        if not isinstance(audio_b64, str) or not audio_b64.strip():
            raise TtsOutputInvalid("Tencent Cloud TTS returned no Audio payload.")
        try:
            audio = base64.b64decode(audio_b64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise TtsOutputInvalid("Tencent Cloud TTS returned invalid base64 audio.") from exc
        if not audio:
            raise TtsOutputInvalid("Tencent Cloud TTS returned empty audio.")
        if len(audio) > self.max_audio_bytes:
            raise TtsOutputInvalid("Tencent Cloud TTS audio exceeded the size limit.")
        est_duration = max(
            0.5,
            round(
                estimate_voiceover_duration_seconds(
                    request.text,
                    language=request.language,
                    speed=request.speed,
                ),
                2,
            ),
        )
        return TtsResult(
            model=request.model or self.model_for_voice(request.voice),
            audio=audio,
            mime_type=mime_type,
            duration_seconds=est_duration,
        )

    async def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        secret_id, secret_key = self._credentials()
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        headers = tencent_cloud_headers(
            credentials=TencentCloudCredentials(
                secret_id=secret_id,
                secret_key=secret_key,
                token=self.token,
            ),
            service=_SERVICE,
            host=self._host,
            action=_ACTION,
            payload=body,
            version=_VERSION,
            region=self.region,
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
            raise TtsProviderUnavailable("Tencent Cloud TTS request timed out.") from exc
        except httpx.RequestError as exc:
            raise TtsProviderUnavailable("Tencent Cloud TTS request failed.") from exc
        if response.status_code >= 400:
            _raise_for_status(response)
        try:
            envelope = response.json()
        except (json.JSONDecodeError, ValueError) as exc:
            raise TtsOutputInvalid("Tencent Cloud TTS returned non-JSON output.") from exc
        if not isinstance(envelope, dict) or not isinstance(envelope.get("Response"), dict):
            raise TtsOutputInvalid("Tencent Cloud TTS returned an unexpected payload.")
        result: dict[str, Any] = envelope["Response"]
        error = result.get("Error")
        if isinstance(error, dict):
            code = error.get("Code") if isinstance(error.get("Code"), str) else None
            message = error.get("Message") if isinstance(error.get("Message"), str) else None
            _raise_provider_error(code, message)
        return result

    def _credentials(self) -> tuple[str, str]:
        try:
            return parse_tencent_mps_secret(self.secret)
        except ProviderCredentialInvalid as exc:
            raise TtsProviderAuthError(
                "The Tencent Cloud TTS credential is invalid. Store it as SecretId:SecretKey.",
                submit_outcome="not_accepted",
            ) from exc


def _raise_for_status(response: httpx.Response) -> NoReturn:
    if response.status_code == 429:
        raise TtsProviderRateLimited(
            "Tencent Cloud TTS rate limit exceeded.", submit_outcome="not_accepted"
        )
    if response.status_code in (401, 403):
        raise TtsProviderAuthError(
            "Tencent Cloud TTS authentication failed.", submit_outcome="not_accepted"
        )
    if response.status_code in (400, 422):
        raise TtsInputUnsupported(
            f"Tencent Cloud TTS rejected request (HTTP {response.status_code}).",
            submit_outcome="not_accepted",
        )
    raise TtsProviderUnavailable(
        f"Tencent Cloud TTS returned HTTP {response.status_code}.",
        submit_outcome="unknown",
    )


def _raise_provider_error(code: str | None, message: str | None) -> NoReturn:
    detail = redact_text(message or code or "Tencent Cloud TTS rejected the request.")
    norm_code = (code or "").lower()
    norm_msg = detail.lower()
    if "requestlimit" in norm_code or "throttl" in norm_code:
        raise TtsProviderRateLimited(detail, submit_outcome="not_accepted")
    if "auth" in norm_code or "unauthorized" in norm_code or "forbidden" in norm_code:
        raise TtsProviderAuthError(
            "Tencent Cloud TTS authentication failed.", submit_outcome="not_accepted"
        )
    if any(tok in norm_code or tok in norm_msg for tok in _ACCOUNT_NOT_READY_MARKERS):
        raise TtsProviderAccountNotReady(
            detail, submit_outcome="not_accepted", allow_fallback=False
        )
    if "invalidparameter" in norm_code or "missingparameter" in norm_code:
        raise TtsInputUnsupported(detail, submit_outcome="not_accepted")
    raise TtsProviderUnavailable(detail, submit_outcome="unknown")


def _synthesize_fake_wav_bytes(duration_seconds: float, *, seed_text: str, sample_rate: int = 24000) -> bytes:
    """Generate a valid playable mono WAV tone simulating spoken cadence (zero external calls)."""
    frames = max(1, int(sample_rate * max(0.3, duration_seconds)))
    digest = hashlib.sha256(seed_text.encode("utf-8")).digest()
    base_freq = 320.0 + (digest[0] % 80)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        samples = bytearray()
        for i in range(frames):
            t = i / sample_rate
            # Gentle speech-like amplitude modulation so ducking tests see realistic envelope.
            env = 0.55 * (0.5 + 0.5 * math.sin(2.0 * math.pi * 3.0 * t))
            sample = int(32767.0 * 0.45 * env * math.sin(2.0 * math.pi * base_freq * t))
            samples.extend(struct.pack("<h", max(-32767, min(32767, sample))))
        wav.writeframes(bytes(samples))
    return buf.getvalue()


class FakeEnglishTtsProvider(TtsProvider):
    """Deterministic zero-egress fake provider used when ``REM_ENGLISH_TTS_PROVIDER=fake``."""

    provider_label = "fake-english-tts"
    default_model = "fake-english-tts-v1"
    is_fake = True

    def __init__(self) -> None:
        self.calls: list[TtsRequest] = []

    async def synthesize(self, request: TtsRequest) -> TtsResult:
        self.calls.append(request)
        duration = max(
            0.8,
            round(
                estimate_voiceover_duration_seconds(
                    request.text,
                    language=request.language,
                    speed=request.speed,
                ),
                2,
            ),
        )
        if request.response_format == "wav":
            audio = _synthesize_fake_wav_bytes(duration, seed_text=request.text)
            mime_type = "audio/wav"
        else:
            digest = hashlib.sha256(
                f"fake-english-tts:{request.language}:{request.voice}:{request.text}".encode()
            ).hexdigest()
            audio = f"ID3FAKE_ENGLISH_TTS:{request.language}:{request.voice}:{digest}:{duration}".encode()
            mime_type = "audio/mpeg" if request.response_format == "mp3" else "audio/ogg"
        return TtsResult(
            model=request.model or self.default_model,
            audio=audio,
            mime_type=mime_type,
            duration_seconds=duration,
        )
