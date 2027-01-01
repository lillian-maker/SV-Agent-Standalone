import json
import logging
from typing import Any, Literal

import httpx

from app.observability.logging import redact_text
from app.observability.metrics import METRICS_REGISTRY
from app.ports.text_provider import (
    TextGenerationRequest,
    TextGenerationResult,
    TextInputUnsupported,
    TextOutputInvalid,
    TextProviderAccountNotReady,
    TextProviderAuthError,
    TextProviderRateLimited,
    TextProviderUnavailable,
)
from app.settings import settings

LOGGER = logging.getLogger(__name__)

_UNSET = object()


class TokenHubTextProvider:
    provider_label = "tokenhub"

    def __init__(
        self,
        *,
        client: httpx.AsyncClient,
        base_url: str,
        api_key: str,
        json_mode: Literal["strict", "plain"] = "strict",
        max_tokens: int | None = None,
        temperature: float | None | object = _UNSET,
        user_agent: str | None = None,
    ) -> None:
        if json_mode not in {"strict", "plain"}:
            raise ValueError("json_mode must be 'strict' or 'plain'")
        self.client = client
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.json_mode = json_mode
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.user_agent = user_agent or settings.provider_user_agent

    async def generate(self, request: TextGenerationRequest) -> TextGenerationResult:
        json_mode = request.json_mode or self.json_mode
        max_tokens = self.max_tokens if self.max_tokens is not None else request.max_tokens
        temperature = request.temperature if self.temperature is _UNSET else self.temperature
        system_prompt = request.system_prompt
        if request.json_schema is not None and request.model:
            system_prompt += " Return only JSON matching this schema: " + json.dumps(
                request.json_schema, ensure_ascii=False, separators=(",", ":")
            )
        user_content: str | list[dict[str, Any]] = request.user_prompt
        if request.image_data_uris:
            user_content = [
                {"type": "text", "text": request.user_prompt},
                *[
                    {
                        "type": "image_url",
                        "image_url": {"url": data_uri},
                    }
                    for data_uri in request.image_data_uris
                ],
            ]
        payload: dict[str, Any] = {
            "model": request.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            "max_tokens": max_tokens,
        }
        if temperature is not None:
            payload["temperature"] = temperature
        if request.json_schema is not None and json_mode == "strict":
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": "step_output",
                    "strict": True,
                    "schema": request.json_schema,
                },
            }
        try:
            response = await self.client.post(
                f"{self.base_url}/chat/completions",
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                    "User-Agent": self.user_agent,
                },
                json=payload,
                timeout=httpx.Timeout(120, connect=10),
            )
        except httpx.TimeoutException as exc:
            raise TextProviderUnavailable("Text provider request timed out.") from exc
        except httpx.RequestError as exc:
            raise TextProviderUnavailable("Text provider request failed.") from exc
        _raise_for_status(response)
        try:
            body = response.json()
            content = body["choices"][0]["message"]["content"]
        except (json.JSONDecodeError, KeyError, IndexError, TypeError, ValueError) as exc:
            raise TextOutputInvalid("Text provider returned an unusable response.") from exc
        if not isinstance(content, str) or not content.strip():
            raise TextOutputInvalid("Text provider returned empty content.")
        usage = body.get("usage")
        return TextGenerationResult(
            model=request.model,
            content=_strip_json_fence(content),
            usage=usage if isinstance(usage, dict) else None,
        )


def _raise_for_status(response: httpx.Response) -> None:
    if response.status_code < 400:
        return
    message = _provider_message(response)
    if response.status_code == 429:
        raise TextProviderRateLimited(
            message, allow_fallback=True, submit_outcome="not_accepted"
        )
    if response.status_code == 402:
        LOGGER.error(
            "upstream provider account not ready (HTTP 402)",
            extra={
                "event": "provider_account_not_ready",
                "provider": "tokenhub",
                "operation": "text",
                "error_code": "PROVIDER_ACCOUNT_NOT_READY",
                "status_code": 402,
                "raw_error": redact_text(message),
            },
        )
        METRICS_REGISTRY.inc_provider_account_not_ready(
            provider="tokenhub",
            operation="text",
        )
        raise TextProviderAccountNotReady(
            message, allow_fallback=False, submit_outcome="not_accepted"
        )
    if response.status_code in (400, 422):
        raise TextInputUnsupported(
            message, allow_fallback=False, submit_outcome="not_accepted"
        )
    if response.status_code in (401, 403):
        raise TextProviderAuthError(
            "Text provider authentication failed.",
            allow_fallback=False,
            submit_outcome="not_accepted",
        )
    raise TextProviderUnavailable(
        message, allow_fallback=False, submit_outcome="unknown"
    )


def _provider_message(response: httpx.Response) -> str:
    try:
        body = response.json()
    except (json.JSONDecodeError, ValueError):
        return f"Text provider returned HTTP {response.status_code}."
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
    return f"Text provider returned HTTP {response.status_code}."


def _strip_json_fence(value: str) -> str:
    text = value.strip()
    if not text.startswith("```"):
        return text
    text = text.strip("`").strip()
    text = text.removeprefix("json")
    return text.strip()
