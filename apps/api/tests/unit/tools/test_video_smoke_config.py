import pytest
from video_smoke.provider_config import (
    IMAGE_PROVIDERS,
    TTS_PROVIDERS,
    SmokeConfigError,
    require_credential,
    require_voice,
    resolve_config,
)


def test_image_registry_covers_both_routes() -> None:
    assert set(IMAGE_PROVIDERS) == {"vod_aigc", "tokenhub"}


def test_tts_registry_covers_both_routes() -> None:
    assert set(TTS_PROVIDERS) == {"tencent_mps", "tokenhub"}


def test_vod_aigc_resolves_defaults() -> None:
    config = resolve_config(
        IMAGE_PROVIDERS["vod_aigc"],
        model=None,
        base_url=None,
        credential_env=None,
        environ={},
    )

    assert config.model == "OG:image2_high"
    assert config.base_url == "https://vod.tencentcloudapi.com"
    assert config.credential_env == "REM_TENCENT_VOD_AIGC_SECRET"


def test_tokenhub_requires_an_explicit_model() -> None:
    with pytest.raises(SmokeConfigError) as exc_info:
        resolve_config(
            IMAGE_PROVIDERS["tokenhub"],
            model=None,
            base_url=None,
            credential_env=None,
            environ={},
        )

    assert exc_info.value.code == "TOKENHUB_MODEL_MISSING"


def test_tokenhub_resolves_model_and_base_url_precedence() -> None:
    config = resolve_config(
        IMAGE_PROVIDERS["tokenhub"],
        model="hy-image-v3.5-preview",
        base_url=None,
        credential_env=None,
        environ={"TOKENHUB_BASE_URL": "https://env.example/v1/"},
    )

    assert config.model == "hy-image-v3.5-preview"
    assert config.base_url == "https://env.example/v1"
    assert config.credential_env == "TOKENHUB_API_KEY"

    explicit = resolve_config(
        IMAGE_PROVIDERS["tokenhub"],
        model="hy-image-v3.5-preview",
        base_url="https://cli.example/v1",
        credential_env=None,
        environ={"TOKENHUB_BASE_URL": "https://env.example/v1"},
    )

    assert explicit.base_url == "https://cli.example/v1"


def test_credential_env_override_and_missing_codes() -> None:
    config = resolve_config(
        IMAGE_PROVIDERS["tokenhub"],
        model="hy-image-v3.5-preview",
        base_url=None,
        credential_env=None,
        environ={},
    )

    assert require_credential(config, {"TOKENHUB_API_KEY": " key "}) == "key"

    with pytest.raises(SmokeConfigError) as exc_info:
        require_credential(config, {})

    assert exc_info.value.code == "TOKENHUB_API_KEY_MISSING"

    overridden = resolve_config(
        IMAGE_PROVIDERS["tokenhub"],
        model="hy-image-v3.5-preview",
        base_url=None,
        credential_env="CUSTOM_KEY",
        environ={"CUSTOM_KEY": "value"},
    )

    assert overridden.credential_env == "CUSTOM_KEY"
    assert require_credential(overridden, {"CUSTOM_KEY": "value"}) == "value"


def test_voice_resolution_uses_provider_specific_env() -> None:
    mps = resolve_config(
        TTS_PROVIDERS["tencent_mps"],
        model=None,
        base_url=None,
        credential_env=None,
        environ={},
    )
    tokenhub = resolve_config(
        TTS_PROVIDERS["tokenhub"],
        model="minimax-speech-2.8-hd",
        base_url=None,
        credential_env=None,
        environ={},
    )

    assert require_voice(mps, None, {"REM_TENCENT_MPS_VOICE_ID": "mps-voice"}) == "mps-voice"
    assert (
        require_voice(tokenhub, None, {"TOKENHUB_TTS_VOICE_ID": "tokenhub-voice"})
        == "tokenhub-voice"
    )
    assert require_voice(tokenhub, "explicit-voice", {}) == "explicit-voice"

    with pytest.raises(SmokeConfigError) as exc_info:
        require_voice(tokenhub, None, {})

    assert exc_info.value.code == "TTS_VOICE_MISSING"
