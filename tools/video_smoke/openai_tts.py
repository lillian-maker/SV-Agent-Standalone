import json
import os
from typing import Any

import httpx
from app.domain.common.product_identity import load_product_identity
from app.ports.tts_provider import (
    TtsBudgetExceeded,
    TtsInputUnsupported,
    TtsOutputInvalid,
    TtsProviderRateLimited,
    TtsProviderUnavailable,
    TtsRequest,
    TtsResult,
)


class OpenAITtsProvider:
    provider_label = "tokenhub"

    def __init__(
        self,
        *,
        client: httpx.AsyncClient,
        base_url: str,
        api_key: str,
        path: str = "/audio/speech",
        user_agent: str | None = None,
    ) -> None:
        self.client = client
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.path = path
        self.user_agent = (
            user_agent
            or os.environ.get("REM_PROVIDER_USER_AGENT")
            or load_product_identity().default_user_agent("0.1.0")
        )

    async def synthesize(self, request: TtsRequest) -> TtsResult:
        payload: dict[str, Any] = {
            "model": request.model,
            "input": request.text,
            "voice": request.voice,
            "response_format": request.response_format,
            "speed": request.speed,
        }
        try:
            response = await self.client.post(
                self.base_url + self.path,
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                    "User-Agent": self.user_agent,
                },
                json=payload,
                timeout=httpx.Timeout(180, connect=10),
            )
        except httpx.TimeoutException as exc:
            raise TtsProviderUnavailable("TTS request timed out.") from exc
        except httpx.RequestError as exc:
            raise TtsProviderUnavailable("TTS request failed.") from exc
        _raise_for_status(response)
        content_type = (
            response.headers.get("content-type", "audio/mpeg").split(";")[0].strip().lower()
        )
        if content_type.startswith("application/json"):
            raise TtsOutputInvalid("TTS provider returned JSON instead of audio.")
        audio = response.content
        if not audio:
            raise TtsOutputInvalid("TTS provider returned empty audio.")
        return TtsResult(
            model=request.model,
            audio=audio,
            mime_type=content_type or "audio/mpeg",
        )


def _raise_for_status(response: httpx.Response) -> None:
    if response.status_code < 400:
        return
    message = _provider_message(response)
    if response.status_code == 429:
        raise TtsProviderRateLimited(message)
    if response.status_code == 402:
        raise TtsBudgetExceeded(message)
    if response.status_code == 400:
        raise TtsInputUnsupported(message)
    if response.status_code in (401, 403):
        raise TtsProviderUnavailable("TTS provider authentication failed.")
    raise TtsProviderUnavailable(message)


def _provider_message(response: httpx.Response) -> str:
    try:
        body = response.json()
    except (json.JSONDecodeError, ValueError):
        return f"TTS provider returned HTTP {response.status_code}."
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict):
            message = error.get("message")
            if isinstance(message, str) and message:
                return message[:300]
        for key in ("message", "Msg", "ErrMsg"):
            value = body.get(key)
            if isinstance(value, str) and value:
                return value[:300]
    return f"TTS provider returned HTTP {response.status_code}."
