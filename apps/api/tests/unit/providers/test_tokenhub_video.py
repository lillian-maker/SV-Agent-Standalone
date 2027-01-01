import json
from typing import Any

import httpx
import pytest

from app.adapters.connectors.ssrf import SsrfGuard
from app.adapters.providers.tokenhub_video import TokenHubVideoProvider
from app.domain.video.contracts import VideoTaskState
from app.ports.video_provider import (
    VideoGenerationRequest,
    VideoInputUnsupported,
    VideoOutputInvalid,
    VideoProviderAccountNotReady,
    VideoProviderAuthError,
    VideoProviderRateLimited,
    VideoProviderUnavailable,
)

BASE_URL = "https://tokenhub.example/v1"


def _request(model: str, **overrides: Any) -> VideoGenerationRequest:
    values: dict[str, Any] = {
        "model": model,
        "prompt": "A baby bottle on a clean kitchen counter, soft morning light.",
        "duration_seconds": 5,
        "resolution": "720p",
        "aspect_ratio": "9:16",
        "idempotency_key": "video-smoke-001",
    }
    values.update(overrides)
    return VideoGenerationRequest(**values)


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


async def test_kling_submit_and_status() -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        calls.append((request.url.path, body))
        if request.url.path == "/v1/wand/kling/text-to-video":
            return httpx.Response(
                200,
                json={"code": 0, "message": "SUCCEED", "data": {"id": "kling-1"}},
            )
        return httpx.Response(
            200,
            json={
                "code": 0,
                "data": [
                    {
                        "status": "succeeded",
                        "outputs": [
                            {
                                "type": "video",
                                "duration": "3.041",
                                "url": "https://cdn.test/kling.mp4",
                            }
                        ],
                    }
                ],
                "tokenhub_usage": {"total_tokens": 180000},
            },
        )

    provider = _provider(handler)
    request = _request("kling-video-v3", resolution="1080p", audio=True, multi_shot=True)
    submission = await provider.submit(request)
    status = await provider.get_status(submission)

    assert submission.task_id == "kling-1"
    assert submission.state is VideoTaskState.QUEUED
    assert calls[0][1]["settings"]["audio"] == "native"
    assert calls[0][1]["settings"]["multi_shot"] is True
    assert calls[0][1]["options"]["external_task_id"] == "video-smoke-001"
    assert status.state is VideoTaskState.SUCCEEDED
    assert status.output_url == "https://cdn.test/kling.mp4"
    assert calls[1][0] == "/v1/wand/kling/tasks/kling-1"


async def test_minimax_submit_and_status() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/wand/minimax-video-v2/generation":
            return httpx.Response(200, json={"task_id": "mm-1"})
        return httpx.Response(
            200,
            json={
                "task": {
                    "status": "succeeded",
                    "content": {"url": "https://cdn.test/minimax.mp4"},
                },
                "tokenhub_usage": {"total_tokens": 42},
            },
        )

    provider = _provider(handler)
    submission = await provider.submit(
        _request("minimax-video-h3", duration_seconds=6, resolution="2K")
    )
    status = await provider.get_status(submission)

    assert submission.task_id == "mm-1"
    assert status.state is VideoTaskState.SUCCEEDED
    assert status.output_url == "https://cdn.test/minimax.mp4"
    assert status.usage == {"total_tokens": 42}


async def test_pixverse_submit_and_status() -> None:
    captured: dict[str, Any] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/wand/pixverse/text-to-video":
            captured.update(json.loads(request.content))
            return httpx.Response(200, json={"ErrCode": 0, "Resp": {"video_id": "pv-1"}})
        return httpx.Response(
            200,
            json={
                "ErrCode": 0,
                "Resp": {
                    "status": 1,
                    "url": "https://cdn.test/pixverse.mp4",
                    "outputWidth": 360,
                    "outputHeight": 640,
                    "duration": 1,
                },
            },
        )

    provider = _provider(handler)
    submission = await provider.submit(
        _request(
            "pixverse-video-c1",
            duration_seconds=1,
            resolution="360p",
            audio=True,
        )
    )
    status = await provider.get_status(submission)

    assert submission.task_id == "pv-1"
    assert captured["quality"] == "360p"
    assert captured["generate_audio_switch"] is True
    assert status.state is VideoTaskState.SUCCEEDED
    assert status.output_url == "https://cdn.test/pixverse.mp4"


async def test_pixverse_moderation_failure_is_failed() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/text-to-video"):
            return httpx.Response(200, json={"ErrCode": 0, "Resp": {"video_id": "pv-2"}})
        return httpx.Response(
            200,
            json={
                "ErrCode": 0,
                "Resp": {"status": 7},
                "ErrMsg": "content rejected",
            },
        )

    provider = _provider(handler)
    submission = await provider.submit(
        _request("pixverse-video-c1", duration_seconds=1, resolution="360p")
    )
    status = await provider.get_status(submission)

    assert status.state is VideoTaskState.FAILED
    assert status.error_code == "VIDEO_CONTENT_REJECTED"


@pytest.mark.parametrize(
    ("status_code", "expected", "expected_outcome", "expected_fallback"),
    [
        (400, VideoInputUnsupported, "not_accepted", False),
        (401, VideoProviderAuthError, "not_accepted", False),
        (402, VideoProviderAccountNotReady, "not_accepted", False),
        (403, VideoProviderAuthError, "not_accepted", False),
        (408, VideoProviderUnavailable, "unknown", False),
        (409, VideoProviderUnavailable, "unknown", False),
        (422, VideoInputUnsupported, "not_accepted", False),
        (429, VideoProviderRateLimited, "not_accepted", True),
        (500, VideoProviderUnavailable, "unknown", False),
        (503, VideoProviderUnavailable, "unknown", False),
    ],
)
async def test_submit_maps_provider_http_errors(
    status_code: int,
    expected: type[Exception],
    expected_outcome: str,
    expected_fallback: bool,
) -> None:
    provider = _provider(
        lambda _request: httpx.Response(status_code, json={"error": {"message": "nope"}})
    )

    with pytest.raises(expected) as failure:
        await provider.submit(_request("pixverse-video-c1", duration_seconds=1, resolution="360p"))

    assert failure.value.submit_outcome == expected_outcome
    assert failure.value.allow_fallback is expected_fallback


async def test_unsupported_resolution_is_rejected_before_a_paid_call() -> None:
    provider = _provider(lambda _request: httpx.Response(200, json={}))

    with pytest.raises(VideoInputUnsupported):
        await provider.submit(_request("minimax-video-h3", duration_seconds=6, resolution="720p"))


async def test_kling_v4_rejects_native_audio() -> None:
    provider = _provider(lambda _request: httpx.Response(200, json={}))

    with pytest.raises(VideoInputUnsupported):
        await provider.submit(_request("kling-video-v4", audio=True))


async def test_kling_image_to_video_payload() -> None:
    captured: dict[str, Any] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"code": 0, "data": {"id": "kling-image-1"}})

    provider = _provider(handler)
    await provider.submit(
        _request(
            "kling-video-v3",
            first_frame_url="https://cdn.test/start.jpg",
            last_frame_url="https://cdn.test/end.jpg",
        )
    )

    body = captured["body"]
    assert captured["path"] == "/v1/wand/kling/image-to-video"
    assert [item["type"] for item in body["contents"]] == [
        "prompt",
        "first_frame",
        "last_frame",
    ]
    assert "aspect_ratio" not in body["settings"]


async def test_kling_v4_uses_omni_for_reference_media() -> None:
    captured: dict[str, Any] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"code": 0, "data": {"id": "kling-omni-1"}})

    provider = _provider(handler)
    await provider.submit(
        _request(
            "kling-video-v4",
            first_frame_url="https://cdn.test/start.jpg",
            reference_image_urls=["https://cdn.test/product.jpg"],
            reference_video_url="https://cdn.test/motion.mp4",
        )
    )

    body = captured["body"]
    assert captured["path"] == "/v1/wand/kling/omni-video"
    assert [item["type"] for item in body["contents"]] == [
        "prompt",
        "first_frame",
        "refer_image",
        "feature_video",
    ]


async def test_kling_motion_control_payload() -> None:
    captured: dict[str, Any] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"code": 0, "data": {"id": "kling-motion-1"}})

    provider = _provider(handler)
    await provider.submit(
        _request(
            "kling-video-motion-control-v3.0",
            first_frame_url="https://cdn.test/character.jpg",
            motion_video_url="https://cdn.test/motion.mp4",
            character_orientation="image",
        )
    )

    body = captured["body"]
    assert captured["path"] == "/v1/wand/kling/motion-control"
    assert [item["type"] for item in body["contents"]] == [
        "prompt",
        "image",
        "video",
    ]
    assert body["settings"] == {
        "character_orientation": "image",
        "audio": "off",
        "resolution": "720p",
    }


async def test_minimax_image_to_video_payload() -> None:
    captured: dict[str, Any] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"task_id": "mm-image-1"})

    provider = _provider(handler)
    await provider.submit(
        _request(
            "minimax-video-h3",
            duration_seconds=6,
            resolution="768P",
            first_frame_url="https://cdn.test/start.jpg",
            last_frame_url="https://cdn.test/end.jpg",
        )
    )

    body = captured["body"]
    assert [item["type"] for item in body["content"]] == [
        "text",
        "image_url",
        "image_url",
    ]
    assert [item.get("role") for item in body["content"]] == [
        None,
        "first_frame",
        "last_frame",
    ]
    assert "ratio" not in body


async def test_pixverse_image_to_video_payload() -> None:
    captured: dict[str, Any] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"ErrCode": 0, "Resp": {"video_id": "pv-image-1"}})

    provider = _provider(handler)
    await provider.submit(
        _request(
            "pixverse-video-c1",
            duration_seconds=1,
            resolution="360p",
            first_frame_url="https://cdn.test/start.jpg",
        )
    )

    body = captured["body"]
    assert captured["path"] == "/v1/wand/pixverse/image-to-video"
    assert body["img_id"] == "https://cdn.test/start.jpg"
    assert "aspect_ratio" not in body


async def test_motion_control_requires_a_motion_video() -> None:
    provider = _provider(lambda _request: httpx.Response(200, json={}))

    with pytest.raises(VideoInputUnsupported):
        await provider.submit(
            _request(
                "kling-video-motion-control-v3.0",
                first_frame_url="https://cdn.test/character.jpg",
            )
        )


async def test_submit_rejects_private_motion_video_url() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        raise AssertionError("Provider must not be called with a private motion_video_url")

    with pytest.raises(VideoInputUnsupported, match="public https URL") as failure:
        await _provider(handler).submit(
            _request(
                "kling-video-motion-control-v3.0",
                first_frame_url="https://cdn.test/first.jpg",
                motion_video_url="https://169.254.169.254/latest/meta-data/",
            )
        )

    assert failure.value.submit_outcome == "not_accepted"
    assert failure.value.allow_fallback is False


@pytest.mark.parametrize(
    ("exc_factory"),
    [
        lambda req: httpx.ReadTimeout("timed out", request=req),
        lambda req: httpx.ConnectError("connection reset", request=req),
    ],
)
async def test_submit_network_errors_are_unknown_no_fallback(exc_factory: Any) -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        raise exc_factory(request)

    with pytest.raises(VideoProviderUnavailable) as failure:
        await _provider(handler).submit(
            _request("pixverse-video-c1", duration_seconds=1, resolution="360p")
        )

    assert failure.value.submit_outcome == "unknown"
    assert failure.value.allow_fallback is False


@pytest.mark.parametrize(
    "response_kwargs",
    [
        {"content": b"not-json", "headers": {"content-type": "text/plain"}},
        {"json": {"code": 0, "data": {}}},
        {"json": {"code": 0, "data": {"id": "../escape"}}},
    ],
)
async def test_submit_unusable_or_invalid_task_id_is_unknown_no_fallback(
    response_kwargs: dict[str, Any],
) -> None:
    provider = _provider(lambda _request: httpx.Response(200, **response_kwargs))

    with pytest.raises(VideoOutputInvalid) as failure:
        await provider.submit(_request("kling-video-v3"))

    assert failure.value.submit_outcome == "unknown"
    assert failure.value.allow_fallback is False


@pytest.mark.parametrize(
    "bad_task_id",
    ["a/b", "a\\b", "a?b=1", "a#frag", "..", "has space"],
)
async def test_status_rejects_unsafe_task_ids(bad_task_id: str) -> None:
    from app.ports.video_provider import VideoSubmission

    called = False

    async def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200, json={})

    provider = _provider(handler)
    submission = VideoSubmission(
        provider="tokenhub",
        model="kling-video-v3",
        task_id=bad_task_id,
        state=VideoTaskState.QUEUED,
    )

    with pytest.raises(VideoInputUnsupported):
        await provider.get_status(submission)

    assert called is False


async def test_idempotency_key_header_sent_on_all_video_families() -> None:
    headers_by_path: dict[str, str | None] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        headers_by_path[request.url.path] = request.headers.get("Idempotency-Key")
        if "kling" in request.url.path:
            return httpx.Response(200, json={"code": 0, "data": {"id": "kling-1"}})
        if "minimax" in request.url.path:
            return httpx.Response(200, json={"task_id": "mm-1"})
        return httpx.Response(200, json={"ErrCode": 0, "Resp": {"video_id": "pv-1"}})

    provider = _provider(handler)
    await provider.submit(_request("kling-video-v3", idempotency_key="idem-kling"))
    await provider.submit(
        _request(
            "minimax-video-h3",
            duration_seconds=6,
            resolution="2K",
            idempotency_key="idem-mm",
        )
    )
    await provider.submit(
        _request(
            "pixverse-video-c1",
            duration_seconds=1,
            resolution="360p",
            idempotency_key="idem-pv",
        )
    )

    assert headers_by_path["/v1/wand/kling/text-to-video"] == "idem-kling"
    assert headers_by_path["/v1/wand/minimax-video-v2/generation"] == "idem-mm"
    assert headers_by_path["/v1/wand/pixverse/text-to-video"] == "idem-pv"


async def test_pixverse_nonzero_errcode_is_not_accepted_no_fallback() -> None:
    provider = _provider(
        lambda _request: httpx.Response(200, json={"ErrCode": 40001, "ErrMsg": "invalid"})
    )

    with pytest.raises(VideoInputUnsupported) as failure:
        await provider.submit(_request("pixverse-video-c1", duration_seconds=1, resolution="360p"))

    assert failure.value.submit_outcome == "not_accepted"
    assert failure.value.allow_fallback is False
