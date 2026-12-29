"""Explicit provider factory for B9 avatar, translation, and dubbing TTS providers.

Correction #1: wired strictly from REM_AVATAR_PROVIDER / REM_TRANSLATION_PROVIDER /
REM_DUBBING_TTS_PROVIDER. Only 'fake' is permitted in B9; unknown values fail closed.
"""

from __future__ import annotations

from app.adapters.providers.fake_avatar import FakeAvatarProvider
from app.adapters.providers.fake_dubbing_tts import FakeDubbingTtsProvider
from app.adapters.providers.fake_translation import FakeTranslationProvider
from app.ports.avatar_provider import AvatarProvider
from app.ports.translation_provider import TranslationProvider
from app.ports.tts_provider import TtsProvider
from app.settings import Settings


def build_avatar_provider(cfg: Settings) -> AvatarProvider:
    if cfg.avatar_provider != "fake":
        raise ValueError(
            f"Unsupported REM_AVATAR_PROVIDER={cfg.avatar_provider!r}; only 'fake' is enabled."
        )
    return FakeAvatarProvider()


def build_translation_provider(cfg: Settings) -> TranslationProvider:
    if cfg.translation_provider != "fake":
        raise ValueError(
            f"Unsupported REM_TRANSLATION_PROVIDER={cfg.translation_provider!r}; only 'fake' is enabled."
        )
    return FakeTranslationProvider()


def build_dubbing_tts_provider(cfg: Settings) -> TtsProvider:
    if cfg.dubbing_tts_provider != "fake":
        raise ValueError(
            f"Unsupported REM_DUBBING_TTS_PROVIDER={cfg.dubbing_tts_provider!r}; only 'fake' is enabled."
        )
    return FakeDubbingTtsProvider()
