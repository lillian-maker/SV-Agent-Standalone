from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class ProviderKind(StrEnum):
    TEXT = "text"
    IMAGE = "image"
    VIDEO = "video"
    VOICE = "voice"
    MUSIC = "music"


class ProviderKey(StrEnum):
    TOKENHUB = "tokenhub"
    VOD = "vod"
    DEEPSEEK = "deepseek"
    OPENAI = "openai"
    ANTHROPIC = "anthropic"
    POYO = "poyo"
    SEEDANCE = "seedance"
    SILICONFLOW = "siliconflow"
    ELEVENLABS = "elevenlabs"


@dataclass(frozen=True, slots=True)
class ProviderDefinition:
    key: ProviderKey
    label: str
    role: str
    kinds: tuple[ProviderKind, ...]
    env_name: str
    default_base_url: str
    default_model: str
    candidate_models: tuple[str, ...]
    required_for_production: bool


PROVIDER_CATALOG: tuple[ProviderDefinition, ...] = (
    ProviderDefinition(
        key=ProviderKey.TOKENHUB,
        label="Tencent TokenHub",
        role="Primary relay for text, vision and media models",
        kinds=(ProviderKind.TEXT, ProviderKind.IMAGE, ProviderKind.VIDEO),
        env_name="TOKENHUB_API_KEY",
        default_base_url="https://tokenhub.tencentmaas.com/v1",
        default_model="deepseek-v4-flash",
        candidate_models=(
            "deepseek-v4-flash",
            "deepseek-v4-pro",
            "kimi-k3",
            "glm-5.2",
            "mimo-v2.6-pro",
            "hy3",
            "hy-vision-2.0-instruct",
            "glm-5v-turbo",
            "hy-mt2-pro",
            "kling-video-v4",
            "kling-video-v3",
            "kling-video-v3-turbo",
            "kling-video-v3-omni",
            "kling-video-motion-control-v3.0",
            "minimax-video-h3",
            "minimax-video-h3-max",
            "pixverse-video-c1",
            "pixverse-video-v6.0",
            "vidu-video-q4-preview",
            "vidu-video-q3-pro",
            "vidu-video-q3-turbo",
            "hy-image-v3.5-preview",
            "hy-image-v3",
            "seedream-image-v5.0-pro",
            "vidu-image-q2",
            "minimax-speech-2.8-hd",
            "minimax-speech-2.8-turbo",
            "minimax-speech-2.6-hd",
            "indextts-2",
            "minimax-music-v3.0",
        ),
        required_for_production=True,
    ),
    ProviderDefinition(
        key=ProviderKey.VOD,
        label="Tencent VOD relay",
        role="Primary relay for text, vision and media models",
        kinds=(ProviderKind.TEXT, ProviderKind.IMAGE, ProviderKind.VIDEO),
        env_name="VOD_API_KEY",
        default_base_url="https://mmu.vod-qcloud.com/v1",
        default_model="gpt-5.4",
        candidate_models=(
            "gpt-5.4",
            "gpt-5.4-mini",
            "gpt-5.5",
            "gpt-5.2",
            "gpt-5-mini",
            "gpt-5.1-chat",
            "gpt-5.3-chat",
            "gemini-3.8-flash",
            "gemini-3.1-pro-preview",
            "deepseek-v3.2",
        ),
        required_for_production=True,
    ),
    ProviderDefinition(
        key=ProviderKey.DEEPSEEK,
        label="DeepSeek",
        role="Production text reasoning",
        kinds=(ProviderKind.TEXT,),
        env_name="DEEPSEEK_API_KEY",
        default_base_url="https://api.deepseek.com/v1",
        default_model="deepseek-v4-pro",
        candidate_models=("deepseek-v4-pro", "deepseek-v4-flash"),
        required_for_production=True,
    ),
    ProviderDefinition(
        key=ProviderKey.OPENAI,
        label="OpenAI compatible",
        role="Fallback text and image",
        kinds=(ProviderKind.TEXT, ProviderKind.IMAGE),
        env_name="OPENAI_API_KEY",
        default_base_url="https://api.openai.com/v1",
        default_model="gpt-4o",
        candidate_models=("gpt-4o", "gpt-4.1", "gpt-image-1", "dall-e-3"),
        required_for_production=False,
    ),
    ProviderDefinition(
        key=ProviderKey.ANTHROPIC,
        label="Anthropic Claude",
        role="Text reasoning candidate",
        kinds=(ProviderKind.TEXT,),
        env_name="ANTHROPIC_API_KEY",
        default_base_url="https://api.anthropic.com",
        default_model="claude-sonnet-4-20250514",
        candidate_models=("claude-sonnet-4-20250514",),
        required_for_production=False,
    ),
    ProviderDefinition(
        key=ProviderKey.POYO,
        label="poyo.ai",
        role="Production image and video route",
        kinds=(ProviderKind.IMAGE, ProviderKind.VIDEO, ProviderKind.MUSIC),
        env_name="POYO_API_KEY",
        default_base_url="https://api.poyo.ai/v1",
        default_model="seedance-2",
        candidate_models=("seedance-2", "seedance-2.0", "gpt-image-2", "generate-music"),
        required_for_production=True,
    ),
    ProviderDefinition(
        key=ProviderKey.SEEDANCE,
        label="Seedance native",
        role="Native video fallback",
        kinds=(ProviderKind.VIDEO,),
        env_name="SEEDANCE_API_KEY",
        default_base_url="https://ark.cn-beijing.volces.com/api/v3",
        default_model="seedance-2.0",
        candidate_models=("seedance-2.0", "seedance-2"),
        required_for_production=False,
    ),
    ProviderDefinition(
        key=ProviderKey.SILICONFLOW,
        label="SiliconFlow CosyVoice",
        role="Production voiceover",
        kinds=(ProviderKind.VOICE,),
        env_name="SILICONFLOW_API_KEY",
        default_base_url="https://api.siliconflow.cn/v1",
        default_model="FunAudioLLM/CosyVoice2-0.5B",
        candidate_models=("FunAudioLLM/CosyVoice2-0.5B",),
        required_for_production=True,
    ),
    ProviderDefinition(
        key=ProviderKey.ELEVENLABS,
        label="ElevenLabs",
        role="Legacy voice fallback",
        kinds=(ProviderKind.VOICE,),
        env_name="ELEVENLABS_API_KEY",
        default_base_url="https://api.elevenlabs.io/v1",
        default_model="eleven_multilingual_v2",
        candidate_models=("eleven_multilingual_v2",),
        required_for_production=False,
    ),
)

_BY_KEY = {definition.key: definition for definition in PROVIDER_CATALOG}


def provider_definition(key: ProviderKey) -> ProviderDefinition:
    return _BY_KEY[key]


def environment_key(definition: ProviderDefinition) -> str:
    return f"REM_{definition.env_name}"


@dataclass(frozen=True, slots=True)
class ProviderCredential:
    provider_key: ProviderKey
    base_url: str
    model: str
    key_last4: str
    enabled: bool
    revision: int
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class ResolvedCredential:
    provider_key: ProviderKey
    base_url: str
    model: str
    api_key: str
    source: str


def mask_secret(secret: str) -> str:
    suffix = secret[-4:] if len(secret) >= 4 else secret
    return f"****{suffix}"
