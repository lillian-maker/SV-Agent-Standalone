"""Unit tests for W6-I3 Tencent Cloud English TTS adapter (mock transport, zero egress)."""

from __future__ import annotations

import base64
import json

import httpx
import pytest

from app.adapters.providers.b9_factory import build_english_tts_provider
from app.adapters.providers.tencent_cloud_tts import (
    FakeEnglishTtsProvider,
    TencentCloudTtsProvider,
)
from app.ports.tts_provider import (
    TtsInputUnsupported,
    TtsProviderAccountNotReady,
    TtsProviderAuthError,
    TtsProviderRateLimited,
    TtsRequest,
)
from app.settings import Settings


def _fake_audio_b64() -> str:
    return base64.b64encode(b"ID3FAKE_TENCENT_TTS_AUDIO_BYTES").decode("ascii")


@pytest.mark.parametrize(
    ("voice", "expected_voice_type", "expected_sample_rate"),
    [
        ("501009", 501009, 24000),
        ("WeWinny", 501009, 24000),
        ("501008", 501008, 24000),
        ("WeJames", 501008, 24000),
        ("101050", 101050, 16000),
        ("WeJack", 101050, 16000),
    ],
)
async def test_tencent_cloud_tts_request_body_and_tc3_signature_headers(
    voice: str,
    expected_voice_type: int,
    expected_sample_rate: int,
) -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            200,
            json={
                "Response": {
                    "Audio": _fake_audio_b64(),
                    "SessionId": "sess-1",
                    "RequestId": "req-1",
                }
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = TencentCloudTtsProvider(
            client=client,
            base_url="https://tts.tencentcloudapi.com",
            secret="AKID_FAKE:KEY_FAKE",
            region="ap-guangzhou",
        )
        result = await provider.synthesize(
            TtsRequest(
                model="tencent-tts-v1",
                text="Rapid Wash in as little as 19 minutes.",
                voice=voice,
                response_format="mp3",
                speed=1.0,
                language="en-US",
            )
        )

    assert len(captured) == 1
    req = captured[0]
    assert str(req.url) == "https://tts.tencentcloudapi.com/"
    assert req.headers["host"] == "tts.tencentcloudapi.com"
    assert req.headers["x-tc-action"] == "TextToVoice"
    assert req.headers["x-tc-version"] == "2019-08-23"
    assert req.headers["x-tc-region"] == "ap-guangzhou"
    assert req.headers["x-tc-timestamp"].isdigit()
    auth = req.headers["authorization"]
    assert auth.startswith("TC3-HMAC-SHA256 Credential=AKID_FAKE/")
    assert "/tts/tc3_request" in auth
    assert "SignedHeaders=content-type;host;x-tc-action" in auth
    assert "Signature=" in auth

    body = json.loads(req.content.decode("utf-8"))
    assert body["Text"] == "Rapid Wash in as little as 19 minutes."
    assert body["VoiceType"] == expected_voice_type
    assert body["PrimaryLanguage"] == 2
    assert body["SampleRate"] == expected_sample_rate
    assert body["Codec"] == "mp3"
    assert body["Speed"] == 0.0
    assert body["Volume"] == 0.0
    assert body["ModelType"] == 1
    assert isinstance(body["SessionId"], str) and body["SessionId"]

    assert result.audio == b"ID3FAKE_TENCENT_TTS_AUDIO_BYTES"
    assert result.mime_type == "audio/mpeg"


async def test_tencent_cloud_tts_rejects_unknown_voice_and_opus_without_http() -> None:
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"Response": {"Audio": _fake_audio_b64()}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = TencentCloudTtsProvider(
            client=client,
            base_url="https://tts.tencentcloudapi.com",
            secret="AKID_FAKE:KEY_FAKE",
        )
        with pytest.raises(TtsInputUnsupported):
            await provider.synthesize(
                TtsRequest(model="tencent-tts-v1", text="Hello", voice="999999", language="en-US")
            )
        with pytest.raises(TtsInputUnsupported):
            await provider.synthesize(
                TtsRequest(
                    model="tencent-tts-v1",
                    text="Hello",
                    voice="501009",
                    response_format="opus",
                    language="en-US",
                )
            )
    assert calls == 0


@pytest.mark.parametrize(
    ("code", "message", "exc_cls"),
    [
        ("AuthFailure.SignatureFailure", "bad sig", TtsProviderAuthError),
        ("RequestLimitExceeded", "too fast", TtsProviderRateLimited),
        ("ResourceUnavailable.InsufficientBalance", "余额不足", TtsProviderAccountNotReady),
        ("InvalidParameterValue.VoiceType", "bad voice", TtsInputUnsupported),
    ],
)
async def test_tencent_cloud_tts_maps_error_codes(
    code: str,
    message: str,
    exc_cls: type[Exception],
) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"Response": {"Error": {"Code": code, "Message": message}}},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = TencentCloudTtsProvider(
            client=client,
            base_url="https://tts.tencentcloudapi.com",
            secret="AKID_FAKE:KEY_FAKE",
        )
        with pytest.raises(exc_cls):
            await provider.synthesize(
                TtsRequest(model="tencent-tts-v1", text="Hello world", voice="501009", language="en-US")
            )


async def test_english_tts_default_config_is_fake_with_zero_egress() -> None:
    cfg = Settings(_env_file=None)
    assert cfg.english_tts_provider == "fake"
    provider = build_english_tts_provider(cfg)
    assert isinstance(provider, FakeEnglishTtsProvider)
    assert provider.is_fake is True
    assert "fake" in provider.provider_label

    res = await provider.synthesize(
        TtsRequest(
            model="fake-english-tts-v1",
            text="Busy mornings don't slow you down.",
            voice="501009",
            response_format="wav",
            language="en-US",
        )
    )
    assert res.audio.startswith(b"RIFF")
    assert res.mime_type == "audio/wav"
    assert res.duration_seconds is not None and res.duration_seconds > 0
