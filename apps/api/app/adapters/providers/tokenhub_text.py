import json
from typing import Any

import httpx

from app.ports.text_provider import (
    TextBudgetExceeded,
    TextGenerationRequest,
    TextGenerationResult,
    TextOutputInvalid,
    TextProviderRateLimited,
    TextProviderUnavailable,
)


class TokenHubTextProvider:
    provider_label = "tokenhub"

    def __init__(
        self,
        *,
        client: httpx.AsyncClient,
        base_url: str,
        api_key: str,
    ) -> None:
        self.client = client
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key

    async def generate(self, request: TextGenerationRequest) -> TextGenerationResult:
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
            "max_tokens": request.max_tokens,
        }
        if request.temperature is not None:
            payload["temperature"] = request.temperature
        if request.json_schema is not None:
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
                    "User-Agent": "Magpie/0.1.1255",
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
        raise TextProviderRateLimited(message)
    if response.status_code == 402:
        raise TextBudgetExceeded(message)
    if response.status_code == 400:
        raise TextProviderUnavailable(message)
    if response.status_code in (401, 403):
        raise TextProviderUnavailable("Text provider authentication failed.")
    raise TextProviderUnavailable(message)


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
