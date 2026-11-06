from dataclasses import dataclass
from enum import StrEnum

from app.domain.providers.credentials import ProviderKey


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
            model="deepseek-v4-flash",
            json_mode=JsonMode.STRICT,
            max_tokens=2500,
            temperature=0.0,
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
            model="deepseek-v4-flash",
            json_mode=JsonMode.STRICT,
            max_tokens=2500,
            temperature=0.2,
        ),
    ),
)

MODEL_ROUTES: dict[str, ModelRoute] = {
    SCRIPT_GENERATION_ROUTE.role: SCRIPT_GENERATION_ROUTE,
    TEXT_GENERATION_ROUTE.role: TEXT_GENERATION_ROUTE,
}


def model_route(role: str) -> ModelRoute:
    try:
        return MODEL_ROUTES[role]
    except KeyError as exc:
        raise KeyError(f"unknown model route: {role}") from exc
