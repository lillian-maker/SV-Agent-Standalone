import os
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Literal

from app.domain.providers.credentials import (
    ProviderKey,
    ResolvedCredential,
    provider_definition,
)

DEFAULT_TOKENHUB_TEXT_MODEL = "deepseek-v4.1-flash"
TOKENHUB_TEXT_MODEL_ENV_VARS: tuple[str, ...] = (
    "REM_TOKENHUB_TEXT_MODEL",
    "REM_TOKENHUB_MODEL",
)
ThinkingMode = Literal["disabled", "enabled"]


class JsonMode(StrEnum):
    STRICT = "strict"
    PLAIN = "plain"


@dataclass(frozen=True, slots=True)
class ModelCandidate:
    provider_key: ProviderKey
    model: str
    json_mode: JsonMode = JsonMode.STRICT
    max_tokens: int = 2500
    temperature: float | None = 0.0
    thinking: ThinkingMode | None = None


@dataclass(frozen=True, slots=True)
class ModelRoute:
    role: str
    candidates: tuple[ModelCandidate, ...]


SCRIPT_GENERATION_ROUTE = ModelRoute(
    role="script.generate",
    candidates=(
        ModelCandidate(
            provider_key=ProviderKey.VOD,
            model="gpt-5.5",
            json_mode=JsonMode.STRICT,
            max_tokens=2500,
            temperature=0.0,
        ),
        ModelCandidate(
            provider_key=ProviderKey.TOKENHUB,
            model=DEFAULT_TOKENHUB_TEXT_MODEL,
            json_mode=JsonMode.STRICT,
            max_tokens=2500,
            temperature=0.0,
            thinking="disabled",
        ),
    ),
)

TEXT_GENERATION_ROUTE = ModelRoute(
    role="text.generate",
    candidates=(
        ModelCandidate(
            provider_key=ProviderKey.VOD,
            model="gpt-5.5",
            json_mode=JsonMode.STRICT,
            max_tokens=2500,
            temperature=0.2,
        ),
        ModelCandidate(
            provider_key=ProviderKey.TOKENHUB,
            model=DEFAULT_TOKENHUB_TEXT_MODEL,
            json_mode=JsonMode.STRICT,
            max_tokens=2500,
            temperature=0.2,
            thinking="disabled",
        ),
    ),
)

MODEL_ROUTES: dict[str, ModelRoute] = {
    SCRIPT_GENERATION_ROUTE.role: SCRIPT_GENERATION_ROUTE,
    TEXT_GENERATION_ROUTE.role: TEXT_GENERATION_ROUTE,
}


def resolve_tokenhub_text_model(environment: Mapping[str, str] | None = None) -> str:
    env: Mapping[str, str] = os.environ if environment is None else environment
    for key in TOKENHUB_TEXT_MODEL_ENV_VARS:
        raw = env.get(key, "").strip()
        if raw:
            return raw
    return DEFAULT_TOKENHUB_TEXT_MODEL


def effective_candidate_model(
    candidate: ModelCandidate,
    credential: ResolvedCredential,
    *,
    environment: Mapping[str, str] | None = None,
) -> str:
    if candidate.provider_key is ProviderKey.TOKENHUB:
        cred_model = credential.model.strip()
        default_model = provider_definition(ProviderKey.TOKENHUB).default_model
        if cred_model and cred_model != default_model:
            return cred_model
        return resolve_tokenhub_text_model(environment) if environment is not None else candidate.model
    return candidate.model


def effective_candidate_thinking(
    candidate: ModelCandidate,
    effective_model: str,
) -> ThinkingMode | None:
    if candidate.provider_key is not ProviderKey.TOKENHUB or candidate.thinking is None:
        return None
    normalized = effective_model.strip()
    if (
        normalized == DEFAULT_TOKENHUB_TEXT_MODEL
        or normalized.startswith(f"{DEFAULT_TOKENHUB_TEXT_MODEL}-")
    ):
        return candidate.thinking
    return None


def model_route(role: str, *, environment: Mapping[str, str] | None = None) -> ModelRoute:
    try:
        base = MODEL_ROUTES[role]
    except KeyError as exc:
        raise KeyError(f"unknown model route: {role}") from exc
    tokenhub_model = resolve_tokenhub_text_model(environment)
    candidates = tuple(
        ModelCandidate(
            provider_key=candidate.provider_key,
            model=tokenhub_model,
            json_mode=candidate.json_mode,
            max_tokens=candidate.max_tokens,
            temperature=candidate.temperature,
            thinking=effective_candidate_thinking(candidate, tokenhub_model),
        )
        if candidate.provider_key is ProviderKey.TOKENHUB and candidate.model != tokenhub_model
        else candidate
        for candidate in base.candidates
    )
    if candidates == base.candidates:
        return base
    return ModelRoute(role=base.role, candidates=candidates)
