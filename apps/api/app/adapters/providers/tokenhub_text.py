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
    TextOutputTruncated,
    TextProviderAccountNotReady,
    TextProviderAuthError,
    TextProviderRateLimited,
    TextProviderUnavailable,
    ThinkingMode,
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
        thinking: ThinkingMode | None = None,
        user_agent: str | None = None,
    ) -> None:
        if json_mode not in {"strict", "plain"}:
            raise ValueError("json_mode must be 'strict' or 'plain'")
        if thinking is not None and thinking not in {"disabled", "enabled"}:
            raise ValueError("thinking must be 'disabled', 'enabled', or None")
        self.client = client
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.json_mode = json_mode
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.thinking = thinking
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
        thinking = request.thinking if request.thinking is not None else self.thinking
        if thinking is not None:
            payload["thinking"] = {"type": thinking}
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
        except (json.JSONDecodeError, ValueError) as exc:
            raise TextOutputInvalid(
                "Text provider returned an unusable response.",
                allow_fallback=False,
                submit_outcome="unknown",
                model=request.model,
                reason="unusable_response",
            ) from exc
        if not isinstance(body, dict):
            raise TextOutputInvalid(
                "Text provider returned an unusable response.",
                allow_fallback=False,
                submit_outcome="unknown",
                model=request.model,
                reason="unusable_response",
            )
        choices = body.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise TextOutputInvalid(
                "Text provider returned an unusable response.",
                allow_fallback=False,
                submit_outcome="unknown",
                model=request.model,
                reason="unusable_response",
            )
        choice = choices[0]
        message = choice.get("message")
        if not isinstance(message, dict):
            raise TextOutputInvalid(
                "Text provider returned an unusable response.",
                allow_fallback=False,
                submit_outcome="unknown",
                model=request.model,
                reason="unusable_response",
            )
        raw_usage = body.get("usage")
        usage: dict[str, Any] | None = raw_usage if isinstance(raw_usage, dict) else None
        raw_finish_reason = choice.get("finish_reason")
        finish_reason: str | None = (
            raw_finish_reason if isinstance(raw_finish_reason, str) else None
        )
        content = message.get("content")
        prompt_tokens, completion_tokens, reasoning_tokens = _usage_token_counts(usage)
        content_empty = not isinstance(content, str) or not content.strip()
        if finish_reason == "length":
            LOGGER.error(
                "text provider output truncated",
                extra={
                    "event": "text_output_truncated",
                    "provider": self.provider_label,
                    "model": request.model,
                    "finish_reason": finish_reason,
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "reasoning_tokens": reasoning_tokens,
                    "content_empty": content_empty,
                },
            )
            raise TextOutputTruncated(
                "Text provider output was truncated (finish_reason=length).",
                allow_fallback=False,
                submit_outcome="accepted",
                usage=usage,
                finish_reason=finish_reason,
                model=request.model,
                reason="truncated",
            )
        if not isinstance(content, str) or content_empty:
            LOGGER.error(
                "text provider returned empty content",
                extra={
                    "event": "text_output_empty",
                    "provider": self.provider_label,
                    "model": request.model,
                    "finish_reason": finish_reason,
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "reasoning_tokens": reasoning_tokens,
                },
            )
            raise TextOutputInvalid(
                "Text provider returned empty content.",
                allow_fallback=False,
                submit_outcome="accepted",
                usage=usage,
                finish_reason=finish_reason,
                model=request.model,
                reason="empty_content",
            )
        return TextGenerationResult(
            model=request.model,
            content=_strip_json_fence(content),
            usage=usage,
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


def _usage_token_counts(
    usage: dict[str, Any] | None,
) -> tuple[int | None, int | None, int | None]:
    if not isinstance(usage, dict):
        return None, None, None
    raw_prompt = usage.get("prompt_tokens")
    if raw_prompt is None:
        raw_prompt = usage.get("input_tokens")
    raw_completion = usage.get("completion_tokens")
    if raw_completion is None:
        raw_completion = usage.get("output_tokens")
    details = usage.get("completion_tokens_details")
    raw_reasoning = (
        details.get("reasoning_tokens")
        if isinstance(details, dict)
        else None
    )
    if raw_reasoning is None:
        raw_reasoning = usage.get("reasoning_tokens")
    return (
        _safe_token_int(raw_prompt),
        _safe_token_int(raw_completion),
        _safe_token_int(raw_reasoning),
    )


def _safe_token_int(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


def _strip_json_fence(value: str) -> str:
    text = value.strip()
    if not text.startswith("```"):
        return text
    text = text.strip("`").strip()
    text = text.removeprefix("json")
    return text.strip()
