import base64
import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from app.adapters.connectors.ssrf import SsrfGuard
from app.adapters.providers.tencent_mps_tts import TencentMpsTtsProvider
from app.ports.tts_provider import (
    TtsInputUnsupported,
    TtsOutputInvalid,
    TtsProviderAccountNotReady,
    TtsProviderAuthError,
    TtsProviderRateLimited,
    TtsProviderUnavailable,
    TtsRequest,
)


class StaticResolver:
    async def resolve(self, host: str) -> tuple[str, ...]:
        if host == "169.254.169.254":
            return ("169.254.169.254",)
        if host == "127.0.0.1":
            return ("127.0.0.1",)
        return ("93.184.216.34",)


class CountingByteStream(httpx.AsyncByteStream):
    def __init__(self, chunk_size: int, total_chunks: int) -> None:
        self.chunk_size = chunk_size
        self.total_chunks = total_chunks
        self.bytes_yielded = 0

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for _ in range(self.total_chunks):
            self.bytes_yielded += self.chunk_size
            yield b"a" * self.chunk_size


def _provider(handler: Any, **kwargs: Any) -> TencentMpsTtsProvider:
    return TencentMpsTtsProvider(
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        base_url="https://mps.tencentcloudapi.com",
        secret="AKIDtest-secret-id:test-secret-key",
        guard=SsrfGuard(StaticResolver()),
        **kwargs,
    )


def _request(**overrides: Any) -> TtsRequest:
    values: dict[str, Any] = {
        "model": "tts-l1-v3",
        "text": "A practical pouch for busy mornings.",
        "voice": "voice-id-from-elevenlabs",
        "response_format": "mp3",
        "speed": 0.9,
    }
    values.update(overrides)
    return TtsRequest(**values)


async def test_tts_signs_text_to_speech_and_returns_audio_data() -> None:
    captured: dict[str, Any] = {}
    audio = b"ID3fake-audio"

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["method"] = request.method
        captured["path"] = request.url.path
        captured["headers"] = dict(request.headers)
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "Response": {
                    "ErrorCode": 0,
                    "Msg": "success",
                    "AudioData": base64.b64encode(audio).decode("ascii"),
                    "ExtInfo": json.dumps({"duration": 1.25}),
                    "RequestId": "request-id",
                }
            },
        )

    result = await _provider(handler).synthesize(_request())

    assert captured["method"] == "POST"
    assert captured["path"] == "/"
    assert captured["headers"]["x-tc-action"] == "TextToSpeech"
    assert captured["headers"]["x-tc-version"] == "2019-06-12"
    assert captured["headers"]["authorization"].startswith(
        "TC3-HMAC-SHA256 Credential=AKIDtest-secret-id/"
    )
    assert captured["body"]["Text"] == "A practical pouch for busy mornings."
    assert captured["body"]["VoiceId"] == "voice-id-from-elevenlabs"
    ext = json.loads(captured["body"]["ExtParam"])
    assert ext["engine"] == "tts-l1"
    assert ext["synExt"]["model"] == "tts-l1-v3"
    assert ext["synExt"]["format"] == "mp3"
    assert ext["synExt"]["speed"] == 0.9
    assert result.audio == audio
    assert result.mime_type == "audio/mpeg"
    assert result.duration_seconds == 1.25


async def test_tts_downloads_audio_url_when_audio_data_is_absent() -> None:
    audio = b"downloaded-audio"
    calls: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.method)
        if request.method == "GET":
            return httpx.Response(
                200,
                headers={"content-type": "audio/wav"},
                content=audio,
            )
        return httpx.Response(
            200,
            json={
                "Response": {
                    "ErrorCode": 0,
                    "AudioUrl": "https://example.test/speech.wav",
                }
            },
        )

    result = await _provider(handler).synthesize(_request(response_format="wav"))

    assert calls == ["POST", "GET"]
    assert result.audio == audio
    assert result.mime_type == "audio/wav"


async def test_tts_rejects_speed_outside_the_mps_range() -> None:
    async def handler(_request: httpx.Request) -> httpx.Response:
        raise AssertionError("The provider must not be called for invalid input.")

    with pytest.raises(TtsInputUnsupported):
        await _provider(handler).synthesize(_request(speed=1.5))


@pytest.mark.parametrize(
    ("status_code", "expected", "expected_outcome"),
    [
        (400, TtsInputUnsupported, "not_accepted"),
        (401, TtsProviderAuthError, "not_accepted"),
        (402, TtsProviderAccountNotReady, "not_accepted"),
        (403, TtsProviderAuthError, "not_accepted"),
        (408, TtsProviderUnavailable, "unknown"),
        (409, TtsProviderUnavailable, "unknown"),
        (422, TtsInputUnsupported, "not_accepted"),
        (429, TtsProviderRateLimited, "not_accepted"),
        (500, TtsProviderUnavailable, "unknown"),
    ],
)
async def test_tts_http_errors_are_mapped(
    status_code: int,
    expected: type[Exception],
    expected_outcome: str,
) -> None:
    provider = _provider(
        lambda _request: httpx.Response(
            status_code,
            json={"Response": {"Error": {"Code": "Failure", "Message": "nope"}}},
        )
    )

    with pytest.raises(expected) as failure:
        await provider.synthesize(_request())

    assert failure.value.submit_outcome == expected_outcome


async def test_tts_provider_error_envelope_is_mapped() -> None:
    provider = _provider(
        lambda _request: httpx.Response(
            200,
            json={
                "Response": {
                    "Error": {
                        "Code": "RequestLimitExceeded",
                        "Message": "slow down",
                    }
                }
            },
        )
    )

    with pytest.raises(TtsProviderRateLimited):
        await provider.synthesize(_request())


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("tts failed: rate limit exceeded(RPM)", TtsProviderRateLimited),
        (
            "method t2a-v2 not have model: eleven_multilingual_v2",
            TtsInputUnsupported,
        ),
    ],
)
async def test_tts_error_code_messages_are_mapped(message: str, expected: type[Exception]) -> None:
    provider = _provider(
        lambda _request: httpx.Response(
            200,
            json={"Response": {"ErrorCode": -414, "Msg": message}},
        )
    )

    with pytest.raises(expected):
        await provider.synthesize(_request())


async def test_tts_rejects_missing_audio() -> None:
    provider = _provider(
        lambda _request: httpx.Response(
            200,
            json={"Response": {"ErrorCode": 0, "Msg": "success"}},
        )
    )

    with pytest.raises(TtsOutputInvalid):
        await provider.synthesize(_request())


async def test_tts_rejects_an_invalid_secret() -> None:
    provider = TencentMpsTtsProvider(
        client=httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _request: httpx.Response(
                    200,
                    json={
                        "Response": {
                            "ErrorCode": 0,
                            "AudioData": base64.b64encode(b"audio").decode("ascii"),
                        }
                    },
                )
            )
        ),
        base_url="https://mps.tencentcloudapi.com",
        secret="not-a-secret-pair",
    )

    with pytest.raises(TtsProviderUnavailable):
        await provider.synthesize(_request())


async def test_describe_voices_uses_the_same_signer() -> None:
    captured: dict[str, Any] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["action"] = request.headers["x-tc-action"]
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "Response": {
                    "ErrorCode": 0,
                    "Voices": [
                        {
                            "VoiceId": "s1_voice",
                            "Name": "新闻女声",
                            "Category": "system",
                        }
                    ],
                }
            },
        )

    voices = await _provider(handler).describe_voices(page_size=1)

    assert captured["action"] == "DescribeVoices"
    assert captured["body"] == {"VoiceType": "system", "PageSize": 1}
    assert voices == [{"VoiceId": "s1_voice", "Name": "新闻女声", "Category": "system"}]


async def test_tts_streams_audio_and_aborts_above_limit() -> None:
    chunk_size = 65536
    max_audio_bytes = 128 * 1024
    stream = CountingByteStream(chunk_size=chunk_size, total_chunks=100)

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, headers={"content-type": "audio/mpeg"}, stream=stream)
        return httpx.Response(
            200,
            json={"Response": {"ErrorCode": 0, "AudioUrl": "https://example.test/big.mp3"}},
        )

    with pytest.raises(TtsOutputInvalid, match="size limit") as failure:
        await _provider(handler, max_audio_bytes=max_audio_bytes).synthesize(_request())

    assert failure.value.submit_outcome == "unknown"
    assert stream.bytes_yielded <= max_audio_bytes + chunk_size


async def test_tts_blocks_audio_url_redirect_to_metadata_without_second_connection() -> None:
    connections: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(
                200,
                json={"Response": {"ErrorCode": 0, "AudioUrl": "https://cdn.example.test/a.mp3"}},
            )
        connections.append(f"{request.url.host}{request.url.path}")
        if request.url.path == "/a.mp3":
            return httpx.Response(
                302,
                headers={"Location": "http://169.254.169.254/latest/meta-data/"},
            )
        raise AssertionError("Metadata redirect must never connect")

    with pytest.raises(TtsOutputInvalid, match="blocked") as failure:
        await _provider(handler).synthesize(_request())

    assert failure.value.submit_outcome == "unknown"
    assert connections == ["93.184.216.34/a.mp3"]


async def test_tts_blocks_private_audio_url() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(
                200,
                json={"Response": {"ErrorCode": 0, "AudioUrl": "http://127.0.0.1/secret.mp3"}},
            )
        raise AssertionError("Private AudioUrl must never be fetched")

    with pytest.raises(TtsOutputInvalid, match="blocked") as failure:
        await _provider(handler).synthesize(_request())

    assert failure.value.submit_outcome == "unknown"


async def test_tts_audio_url_download_failure_after_200_is_unknown() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(502, content=b"bad gateway")
        return httpx.Response(
            200,
            json={
                "Response": {
                    "ErrorCode": 0,
                    "AudioUrl": "https://example.test/speech.mp3",
                }
            },
        )

    with pytest.raises(TtsProviderUnavailable) as failure:
        await _provider(handler).synthesize(_request())

    assert failure.value.submit_outcome == "unknown"


async def test_tts_timeout_is_unknown() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout", request=request)

    with pytest.raises(TtsProviderUnavailable) as failure:
        await _provider(handler).synthesize(_request())

    assert failure.value.submit_outcome == "unknown"
