"""W5-FIX10 unit tests: PixVerse reference-to-video vs image-to-video routing."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from app.adapters.connectors.ssrf import SsrfGuard
from app.adapters.providers.tokenhub_video import TokenHubVideoProvider
from app.domain.video.consistency import resolve_provider_duration, resolve_shot_video_request
from app.domain.video.contracts import VideoTaskState
from app.ports.video_provider import VideoGenerationRequest, VideoInputUnsupported

BASE_URL = "https://tokenhub.example/v1"


class _PublicResolver:
    async def resolve(self, host: str) -> tuple[str, ...]:
        if host in {"127.0.0.1", "169.254.169.254"}:
            return (host,)
        return ("93.184.216.34",)


def _provider(handler: Any) -> TokenHubVideoProvider:
    return TokenHubVideoProvider(
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        base_url=BASE_URL,
        api_key="test-secret",
        ssrf_guard=SsrfGuard(_PublicResolver()),
    )


def _request(**overrides: Any) -> VideoGenerationRequest:
    values: dict[str, Any] = {
        "model": "pixverse-video-c1",
        "prompt": "A brushed titanium cup on a minimal oak desk.",
        "duration_seconds": 5,
        "resolution": "720p",
        "aspect_ratio": "9:16",
        "idempotency_key": "pv-ref-idem-1",
    }
    values.update(overrides)
    return VideoGenerationRequest(**values)


async def test_pixverse_reference_to_video_payload_and_shared_status_polling() -> None:
    calls: list[tuple[str, str, dict[str, Any], str | None]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        calls.append(
            (request.method, request.url.path, body, request.headers.get("Idempotency-Key"))
        )
        if request.method == "POST":
            return httpx.Response(200, json={"ErrCode": 0, "Resp": {"video_id": "pv-ref-1"}})
        return httpx.Response(
            200,
            json={
                "ErrCode": 0,
                "Resp": {"status": 1, "url": "https://cdn.test/ref-out.mp4"},
            },
        )

    provider = _provider(handler)
    req = _request(
        reference_image_urls=["https://cdn.test/ref1.png", "https://cdn.test/ref2.png"],
        aspect_ratio="9:16",
        duration_seconds=5,
        resolution="720p",
        audio=True,
        seed=42,
        first_frame_url=None,
        last_frame_url=None,
        idempotency_key="pv-ref-idem-1",
    )
    submission = await provider.submit(req)
    status = await provider.get_status(submission)

    assert calls[0][0] == "POST"
    assert calls[0][1] == "/v1/wand/pixverse/reference-to-video"
    assert calls[0][3] == "pv-ref-idem-1"
    body = calls[0][2]
    assert body == {
        "model": "pixverse-video-c1",
        "prompt": req.prompt,
        "image_references": [
            {"img_id": "https://cdn.test/ref1.png", "type": "subject"},
            {"img_id": "https://cdn.test/ref2.png", "type": "subject"},
        ],
        "aspect_ratio": "9:16",
        "duration": 5,
        "quality": "720p",
        "generate_audio_switch": True,
        "seed": 42,
    }
    assert "img_id" not in body
    assert "img_ids" not in body

    assert submission.task_id == "pv-ref-1"
    assert calls[1][0] == "GET"
    assert calls[1][1] == "/v1/wand/pixverse/tasks/pv-ref-1"
    assert status.state is VideoTaskState.SUCCEEDED
    assert status.output_url == "https://cdn.test/ref-out.mp4"

    # When seed is None, seed key must be omitted.
    calls.clear()
    await provider.submit(
        _request(
            reference_image_urls=["https://cdn.test/ref1.png"],
            seed=None,
        )
    )
    assert calls[0][1] == "/v1/wand/pixverse/reference-to-video"
    assert "seed" not in calls[0][2]


async def test_pixverse_reference_to_video_passes_data_uri_verbatim() -> None:
    captured: dict[str, Any] = {}
    data_uri = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAAB"

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"ErrCode": 0, "Resp": {"video_id": "pv-data-1"}})

    provider = _provider(handler)
    await provider.submit(_request(reference_image_urls=[data_uri], aspect_ratio="9:16"))

    assert captured["path"] == "/v1/wand/pixverse/reference-to-video"
    assert captured["body"]["image_references"] == [{"img_id": data_uri, "type": "subject"}]
    assert captured["body"]["aspect_ratio"] == "9:16"
    assert "img_id" not in captured["body"]
    assert "img_ids" not in captured["body"]


async def test_pixverse_first_frame_stays_image_to_video_without_img_ids_or_aspect_ratio() -> None:
    captured: dict[str, Any] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"ErrCode": 0, "Resp": {"video_id": "pv-i2v-1"}})

    provider = _provider(handler)
    await provider.submit(
        _request(
            first_frame_url="https://cdn.test/first.jpg",
            seed=9,
        )
    )

    body = captured["body"]
    assert captured["path"] == "/v1/wand/pixverse/image-to-video"
    assert body["img_id"] == "https://cdn.test/first.jpg"
    assert "img_ids" not in body
    assert "image_references" not in body
    assert "aspect_ratio" not in body
    assert body["seed"] == 9


async def test_pixverse_start_end_and_text_to_video_unchanged() -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.url.path, json.loads(request.content)))
        return httpx.Response(200, json={"ErrCode": 0, "Resp": {"video_id": "pv-ok"}})

    provider = _provider(handler)
    await provider.submit(
        _request(
            first_frame_url="https://cdn.test/start.jpg",
            last_frame_url="https://cdn.test/end.jpg",
        )
    )
    await provider.submit(_request())

    se_path, se_body = calls[0]
    assert se_path == "/v1/wand/pixverse/start-end-to-video"
    assert se_body["first_frame_img"] == "https://cdn.test/start.jpg"
    assert se_body["last_frame_img"] == "https://cdn.test/end.jpg"
    assert "img_ids" not in se_body
    assert "image_references" not in se_body
    assert "aspect_ratio" not in se_body

    t2v_path, t2v_body = calls[1]
    assert t2v_path == "/v1/wand/pixverse/text-to-video"
    assert t2v_body["aspect_ratio"] == "9:16"
    assert "img_id" not in t2v_body
    assert "img_ids" not in t2v_body
    assert "image_references" not in t2v_body


async def test_pixverse_reference_images_limit_accepts_7_and_rejects_8_before_http() -> None:
    calls = 0
    captured_body: dict[str, Any] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        captured_body.update(json.loads(request.content))
        return httpx.Response(200, json={"ErrCode": 0, "Resp": {"video_id": "pv-7"}})

    provider = _provider(handler)
    refs_7 = [f"https://cdn.test/ref-{i}.png" for i in range(7)]
    await provider.submit(_request(reference_image_urls=refs_7))
    assert calls == 1
    assert len(captured_body["image_references"]) == 7

    calls = 0
    refs_8 = [f"https://cdn.test/ref-{i}.png" for i in range(8)]
    with pytest.raises(VideoInputUnsupported) as failure:
        await provider.submit(_request(reference_image_urls=refs_8))

    assert calls == 0
    assert failure.value.submit_outcome == "not_accepted"
    assert failure.value.allow_fallback is False


async def test_pixverse_rejects_mixing_frames_and_reference_images() -> None:
    called = False

    async def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200, json={})

    provider = _provider(handler)
    with pytest.raises(VideoInputUnsupported):
        await provider.submit(
            _request(
                first_frame_url="https://cdn.test/first.jpg",
                reference_image_urls=["https://cdn.test/ref.png"],
            )
        )
    assert called is False


async def test_pixverse_consistency_decision_routes_to_reference_to_video() -> None:
    data_uri = "data:image/png;base64,AAA"
    decision = resolve_shot_video_request(
        model="pixverse-video-c1",
        duration_seconds=resolve_provider_duration("pixverse-video-c1", 5.0),
        resolution="720p",
        aspect_ratio="9:16",
        product_primary_image_url=data_uri,
    )
    assert decision.mode == "reference_images"
    assert decision.first_frame_url is None
    assert decision.reference_image_urls == (data_uri,)
    assert decision.degraded_fields == ()

    captured: dict[str, Any] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"ErrCode": 0, "Resp": {"video_id": "pv-cons-1"}})

    provider = _provider(handler)
    req = _request(
        aspect_ratio="9:16",
        first_frame_url=decision.first_frame_url,
        last_frame_url=decision.last_frame_url,
        reference_image_urls=list(decision.reference_image_urls),
        seed=decision.seed,
        audio=decision.audio,
    )
    await provider.submit(req)

    assert captured["path"] == "/v1/wand/pixverse/reference-to-video"
    assert captured["body"]["aspect_ratio"] == "9:16"
    assert captured["body"]["image_references"][0]["img_id"] == data_uri
    assert "img_ids" not in captured["body"]
