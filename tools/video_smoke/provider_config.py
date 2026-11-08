"""Provider wiring shared by the paid smoke tools.

Each capability declares its routes in one table so the scripts do not
scatter provider-specific env names and model defaults across branches.
"""

from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SmokeProviderSpec:
    name: str
    default_model: str | None
    default_base_url: str
    base_url_env: str
    credential_env: str
    credential_missing_code: str
    voice_env: str | None = None


@dataclass(frozen=True, slots=True)
class ResolvedSmokeConfig:
    provider: SmokeProviderSpec
    model: str
    base_url: str
    credential_env: str


class SmokeConfigError(Exception):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


IMAGE_PROVIDERS: dict[str, SmokeProviderSpec] = {
    "vod_aigc": SmokeProviderSpec(
        name="vod_aigc",
        default_model="OG:image2_high",
        default_base_url="https://vod.tencentcloudapi.com",
        base_url_env="REM_TENCENT_VOD_AIGC_BASE_URL",
        credential_env="REM_TENCENT_VOD_AIGC_SECRET",
        credential_missing_code="TENCENT_VOD_AIGC_SECRET_MISSING",
    ),
    "tokenhub": SmokeProviderSpec(
        name="tokenhub",
        default_model=None,
        default_base_url="https://tokenhub.tencentmaas.com/v1",
        base_url_env="TOKENHUB_BASE_URL",
        credential_env="TOKENHUB_API_KEY",
        credential_missing_code="TOKENHUB_API_KEY_MISSING",
    ),
}

TTS_PROVIDERS: dict[str, SmokeProviderSpec] = {
    "tencent_mps": SmokeProviderSpec(
        name="tencent_mps",
        default_model="tts-l1-v3",
        default_base_url="https://mps.tencentcloudapi.com",
        base_url_env="REM_TENCENT_MPS_BASE_URL",
        credential_env="REM_TENCENT_MPS_SECRET",
        credential_missing_code="TENCENT_MPS_SECRET_MISSING",
        voice_env="REM_TENCENT_MPS_VOICE_ID",
    ),
    "tokenhub": SmokeProviderSpec(
        name="tokenhub",
        default_model=None,
        default_base_url="https://tokenhub.tencentmaas.com/v1",
        base_url_env="TOKENHUB_BASE_URL",
        credential_env="TOKENHUB_API_KEY",
        credential_missing_code="TOKENHUB_API_KEY_MISSING",
        voice_env="TOKENHUB_TTS_VOICE_ID",
    ),
}


def resolve_config(
    spec: SmokeProviderSpec,
    *,
    model: str | None,
    base_url: str | None,
    credential_env: str | None,
    environ: Mapping[str, str],
) -> ResolvedSmokeConfig:
    resolved_model = (model or spec.default_model or "").strip()
    if not resolved_model:
        raise SmokeConfigError(
            f"{spec.name.upper()}_MODEL_MISSING",
            f"Pass --model with a {spec.name} model id.",
        )
    resolved_base_url = (
        base_url or environ.get(spec.base_url_env) or spec.default_base_url
    ).strip()
    return ResolvedSmokeConfig(
        provider=spec,
        model=resolved_model,
        base_url=resolved_base_url.rstrip("/"),
        credential_env=credential_env or spec.credential_env,
    )


def require_credential(config: ResolvedSmokeConfig, environ: Mapping[str, str]) -> str:
    value = environ.get(config.credential_env, "").strip()
    if not value:
        raise SmokeConfigError(
            config.provider.credential_missing_code,
            f"Set {config.credential_env} before running.",
        )
    return value


def require_voice(
    config: ResolvedSmokeConfig,
    voice_id: str | None,
    environ: Mapping[str, str],
) -> str:
    from_env = (
        environ.get(config.provider.voice_env, "") if config.provider.voice_env else ""
    )
    value = (voice_id or from_env).strip()
    if not value:
        env_hint = (
            f" or set {config.provider.voice_env}" if config.provider.voice_env else ""
        )
        raise SmokeConfigError(
            "TTS_VOICE_MISSING",
            f"Pass --voice-id{env_hint}.",
        )
    return value
