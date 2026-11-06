import json
from typing import Any

import httpx
import pytest

from app.adapters.providers.openai_tts import OpenAITtsProvider
from app.ports.tts_provider import (
    TtsBudgetExceeded,
    TtsInputUnsupported,
    TtsOutputInvalid,
    TtsProviderRateLimited,
    TtsProviderUnavailable,
    TtsRequest,
)


def _provider(handler: Any) -> OpenAITtsProvider:
    return OpenAITtsProvider(
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        base_url="https://tokenhub.example/v1",
        api_key="test-secret",
    )


def _request() -> TtsRequest:
    return TtsRequest(
        model="minimax-speech-2.8-hd",
        text="A practical pouch for busy mornings.",
        voice="female-shaonv",
        response_format="mp3",
    )


async def test_tts_sends_openai_payload_and_returns_audio() -> None:
    captured: dict[str, Any] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            headers={"content-type": "audio/mpeg"},
            content=b"ID3fake-audio",
        )

    result = await _provider(handler).synthesize(_request())

    assert captured["path"] == "/v1/audio/speech"
    assert captured["body"]["model"] == "minimax-speech-2.8-hd"
    assert captured["body"]["input"] == "A practical pouch for busy mornings."
    assert captured["body"]["voice"] == "female-shaonv"
    assert result.audio == b"ID3fake-audio"
    assert result.mime_type == "audio/mpeg"


@pytest.mark.parametrize(
    ("status_code", "expected"),
    [
        (402, TtsBudgetExceeded),
        (429, TtsProviderRateLimited),
        (400, TtsInputUnsupported),
        (404, TtsProviderUnavailable),
        (500, TtsProviderUnavailable),
    ],
)
async def test_tts_errors_are_mapped(status_code: int, expected: type[Exception]) -> None:
    provider = _provider(
        lambda _request: httpx.Response(status_code, json={"error": {"message": "nope"}})
    )

    with pytest.raises(expected):
        await provider.synthesize(_request())


async def test_json_instead_of_audio_is_invalid() -> None:
    provider = _provider(
        lambda _request: httpx.Response(
            200,
            headers={"content-type": "application/json"},
            json={"error": {"message": "not audio"}},
        )
    )

    with pytest.raises(TtsOutputInvalid):
        await provider.synthesize(_request())
