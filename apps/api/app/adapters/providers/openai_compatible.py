import json
from typing import Any, Literal, cast

import httpx
from pydantic import ValidationError

from app.domain.scripts.models import ScriptDraft
from app.ports.script_provider import (
    ProviderOutputInvalid,
    ProviderRateLimited,
    ProviderUnavailable,
    ScriptGenerationRequest,
)

JsonMode = Literal["strict", "plain"]


def _strict_json_schema(value: object) -> object:
    if isinstance(value, dict):
        strict = {key: _strict_json_schema(item) for key, item in value.items()}
        properties = strict.get("properties")
        if isinstance(properties, dict):
            strict["additionalProperties"] = False
            strict["required"] = list(properties)
        return strict
    if isinstance(value, list):
        return [_strict_json_schema(item) for item in value]
    return value


class OpenAICompatibleScriptProvider:
    def __init__(
        self,
        *,
        client: httpx.AsyncClient,
        base_url: str,
        model: str,
        api_key: str,
        json_mode: JsonMode = "strict",
        max_tokens: int | None = None,
        temperature: float | None = 0.0,
        thinking: Literal["disabled", "enabled"] | None = None,
    ) -> None:
        if json_mode not in {"strict", "plain"}:
            raise ValueError("json_mode must be 'strict' or 'plain'")
        if thinking is not None and thinking not in {"disabled", "enabled"}:
            raise ValueError("thinking must be 'disabled', 'enabled', or None")
        self.client = client
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.json_mode = json_mode
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.thinking = thinking
        self.last_attempt_count = 0
        self.last_usage: dict[str, Any] | None = None
        self.provider_label = "openai_compatible"

    async def generate(self, request: ScriptGenerationRequest) -> ScriptDraft:
        if (
            request.pattern_definition.is_v2_contract
            or request.pattern_definition.voiceover_mode == "embedded_claim"
        ):
            system_content = (
                "Return only a JSON script matching the supplied schema. "
                "Use voiceover_mode='embedded_claim' and populate shots[].voiceover_segments "
                "whose concatenation equals shots[].voiceover. "
                "kind='connective' allows natural conversational phrasing with ZERO digits, "
                "ZERO number words+units, ZERO unbound efficacy/material/certification claims, "
                "and ZERO comparatives/superlatives/scarcity. "
                "kind='claim' MUST carry a confirmed fact_id and copy one supplied fact claim "
                "verbatim without paraphrasing, abbreviating, or combining claims. "
                "Never render excluded facts in any field. "
                "Respect the per-shot speaking-rate budget reserving a 0.25s breath margin: "
                "words/han chars <= floor(speaking_rate.max * (duration_seconds - 0.25)). "
                "Provide concrete per-shot visual, action, camera, purpose, and "
                "recommended_shot_class (T1-T6 enum)."
            )
        else:
            system_content = (
                "Return only a JSON script matching the supplied schema. "
                "Use only supplied facts and bind each product claim to fact IDs. "
                "Never render excluded facts in any visible script field. "
                "Every shots[].voiceover and shots[].caption must be copied verbatim "
                "from one supplied fact claim. Do not paraphrase, add words, or combine claims. "
                "The declared product_claims entry must be that exact same string. "
                "Respect each shot's start and end seconds and the pattern speaking_rate: "
                "the voiceover word count must not exceed duration_seconds * speaking_rate.max."
            )
        if self.json_mode == "plain":
            system_content += " Schema: " + self._schema_text()
        messages: list[dict[str, str]] = [
            {"role": "system", "content": system_content},
            {"role": "user", "content": self._provider_input(request)},
        ]
        invalid_content = ""
        for attempt in range(2):
            self.last_attempt_count = attempt + 1
            if attempt:
                messages.extend(
                    [
                        {"role": "assistant", "content": invalid_content[:8000]},
                        {
                            "role": "user",
                            "content": "Repair the format. Return only valid JSON matching the schema.",
                        },
                    ]
                )
            try:
                invalid_content = await self._request_completion(messages)
            except (ProviderRateLimited, ProviderUnavailable, ProviderOutputInvalid) as exc:
                exc.attempt_count = self.last_attempt_count
                raise
            try:
                return ScriptDraft.model_validate_json(_strip_json_fence(invalid_content))
            except (ValidationError, ValueError, json.JSONDecodeError):
                continue
        raise ProviderOutputInvalid(
            "Provider output did not match ScriptDraft",
            attempt_count=self.last_attempt_count,
        )

    @staticmethod
    def _provider_input(request: ScriptGenerationRequest) -> str:
        payload = request.model_dump(mode="json")
        payload.pop("audience", None)
        payload.pop("promotion", None)
        pattern = payload.get("pattern_definition")
        if isinstance(pattern, dict):
            pattern.pop("audience_policy", None)
            pattern.pop("server_owned_copy", None)
            pattern.pop("cta_policy", None)
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

    @staticmethod
    def _schema() -> dict[str, Any]:
        return cast(dict[str, Any], _strict_json_schema(ScriptDraft.model_json_schema()))

    @classmethod
    def _schema_text(cls) -> str:
        return json.dumps(cls._schema(), ensure_ascii=False, separators=(",", ":"))

    async def _request_completion(self, messages: list[dict[str, str]]) -> str:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
        }
        if self.json_mode == "strict":
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": "script_draft",
                    "strict": True,
                    "schema": self._schema(),
                },
            }
        if self.max_tokens is not None:
            payload["max_tokens"] = self.max_tokens
        if self.temperature is not None:
            payload["temperature"] = self.temperature
        if self.thinking is not None:
            payload["thinking"] = {"type": self.thinking}
        try:
            response = await self.client.post(
                f"{self.base_url}/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json=payload,
                timeout=httpx.Timeout(120, connect=10),
            )
        except httpx.TimeoutException as exc:
            raise ProviderUnavailable("Provider request timed out") from exc
        except httpx.RequestError as exc:
            raise ProviderUnavailable("Provider request failed") from exc

        if response.status_code == 429:
            raise ProviderRateLimited("Provider rate limit reached")
        try:
            response.raise_for_status()
            body = response.json()
            content = body["choices"][0]["message"]["content"]
            usage = body.get("usage")
            self.last_usage = usage if isinstance(usage, dict) else None
        except (httpx.HTTPStatusError, KeyError, IndexError, TypeError, ValueError) as exc:
            raise ProviderUnavailable("Provider returned an unusable response") from exc
        if not isinstance(content, str):
            raise ProviderOutputInvalid("Provider content must be a JSON string")
        return content


def _strip_json_fence(value: str) -> str:
    text = value.strip()
    if not text.startswith("```"):
        return text
    text = text.strip("`").strip()
    return text.removeprefix("json").strip()
