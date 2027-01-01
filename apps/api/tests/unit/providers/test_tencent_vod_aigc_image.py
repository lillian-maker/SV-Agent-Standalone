import json
from typing import Any

import httpx
import pytest

from app.adapters.providers.tencent_vod_aigc_image import (
    TencentVodAigcImageProvider,
)
from app.ports.image_provider import (
    ImageGenerationRequest,
    ImageInputUnsupported,
    ImageOutputInvalid,
    ImageProviderAccountNotReady,
    ImageProviderAuthError,
    ImageProviderRateLimited,
    ImageProviderUnavailable,
)


def _provider(handler: Any) -> TencentVodAigcImageProvider:
    return TencentVodAigcImageProvider(
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        base_url="https://vod.tencentcloudapi.com",
        secret="1234567890:AKIDtest-secret-id:test-secret-key",
        poll_interval_seconds=0.01,
        max_polls=3,
    )


def _request(**overrides: Any) -> ImageGenerationRequest:
    values: dict[str, Any] = {
        "model": "OG:image2_high",
        "prompt": "A white baby bottle on a clean kitchen counter",
        "size": "1024x1792",
        "n": 1,
        "response_format": "url",
        "idempotency_key": "project-1-keyframe-images",
    }
    values.update(overrides)
    return ImageGenerationRequest(**values)


async def test_creates_an_image_task_and_polls_to_a_url() -> None:
    captured: dict[str, Any] = {}
    detail_calls = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal detail_calls
        captured.setdefault("headers", []).append(dict(request.headers))
        captured.setdefault("bodies", []).append(json.loads(request.content))
        action = request.headers["x-tc-action"]
        if action == "CreateAigcImageTask":
            return httpx.Response(200, json={"Response": {"TaskId": "task-1"}})
        detail_calls += 1
        return httpx.Response(
            200,
            json={
                "Response": {
                    "TaskId": "task-1",
                    "TaskType": "AigcImageTask",
                    "Status": "FINISH",
                    "AigcImageTask": {
                        "Status": "FINISH",
                        "ErrCode": 0,
                        "ErrCodeExt": "",
                        "Output": {
                            "FileInfos": [
                                {
                                    "FileUrl": "https://example.test/image.png",
                                    "FileType": "png",
                                }
                            ]
                        },
                    },
                }
            },
        )

    result = await _provider(handler).generate(_request())

    create = captured["bodies"][0]
    assert create["SubAppId"] == 1234567890
    assert create["ModelName"] == "OG"
    assert create["ModelVersion"] == "image2_high"
    assert create["Prompt"] == "A white baby bottle on a clean kitchen counter"
    assert create["OutputConfig"]["Resolution"] == "2K"
    assert create["OutputConfig"]["AspectRatio"] == "9:16"
    assert create["OutputConfig"]["OutputImageCount"] == 1
    assert create["SessionId"] == "project-1-keyframe-images"
    assert captured["headers"][0]["x-tc-action"] == "CreateAigcImageTask"
    assert "/vod/tc3_request" in captured["headers"][0]["authorization"]
    assert detail_calls == 1
    assert result.images[0].url == "https://example.test/image.png"
    assert result.provider_task_id == "task-1"


async def test_reference_images_are_mapped_to_url_and_base64() -> None:
    captured: dict[str, Any] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        action = request.headers["x-tc-action"]
        if action == "CreateAigcImageTask":
            captured["body"] = json.loads(request.content)
            return httpx.Response(200, json={"Response": {"TaskId": "task-1"}})
        return httpx.Response(
            200,
            json={
                "Response": {
                    "Status": "FINISH",
                    "AigcImageTask": {
                        "ErrCode": 0,
                        "ErrCodeExt": "",
                        "Output": {"FileInfos": [{"FileUrl": "https://example.test/image.png"}]},
                    },
                }
            },
        )

    await _provider(handler).generate(
        _request(
            reference_images=(
                "https://example.test/reference.png",
                "data:image/png;base64,ZmFrZQ==",
            )
        )
    )

    assert captured["body"]["FileInfos"] == [
        {"Type": "Url", "Url": "https://example.test/reference.png"},
        {"Type": "Base64", "Base64": "ZmFrZQ=="},
    ]


async def test_polling_waits_for_processing_to_finish() -> None:
    calls = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        if request.headers["x-tc-action"] == "CreateAigcImageTask":
            return httpx.Response(200, json={"Response": {"TaskId": "task-1"}})
        calls += 1
        status = "PROCESSING" if calls == 1 else "FINISH"
        return httpx.Response(
            200,
            json={
                "Response": {
                    "Status": status,
                    "AigcImageTask": {
                        "ErrCode": 0,
                        "ErrCodeExt": "",
                        "Output": {"FileInfos": [{"FileUrl": "https://example.test/image.png"}]},
                    },
                }
            },
        )

    result = await _provider(handler).generate(_request())

    assert calls == 2
    assert result.images[0].url == "https://example.test/image.png"


async def test_polling_recovers_from_a_transient_network_error() -> None:
    detail_calls = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal detail_calls
        if request.headers["x-tc-action"] == "CreateAigcImageTask":
            return httpx.Response(200, json={"Response": {"TaskId": "task-1"}})
        detail_calls += 1
        if detail_calls == 1:
            raise httpx.ConnectError("temporary failure", request=request)
        return httpx.Response(
            200,
            json={
                "Response": {
                    "Status": "FINISH",
                    "AigcImageTask": {
                        "ErrCode": 0,
                        "ErrCodeExt": "",
                        "Output": {"FileInfos": [{"FileUrl": "https://example.test/image.png"}]},
                    },
                }
            },
        )

    result = await _provider(handler).generate(_request())

    assert detail_calls == 2
    assert result.images[0].url == "https://example.test/image.png"


async def test_task_error_is_mapped() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.headers["x-tc-action"] == "CreateAigcImageTask":
            return httpx.Response(200, json={"Response": {"TaskId": "task-1"}})
        return httpx.Response(
            200,
            json={
                "Response": {
                    "Status": "FINISH",
                    "AigcImageTask": {
                        "ErrCode": 0,
                        "ErrCodeExt": "RequestLimitExceeded",
                        "Message": "slow down",
                    },
                }
            },
        )

    with pytest.raises(ImageProviderRateLimited):
        await _provider(handler).generate(_request())


async def test_timeout_is_reported() -> None:
    provider = TencentVodAigcImageProvider(
        client=httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(
                    200,
                    json={"Response": {"TaskId": "task-1"}}
                    if request.headers["x-tc-action"] == "CreateAigcImageTask"
                    else {"Response": {"Status": "PROCESSING"}},
                )
            )
        ),
        base_url="https://vod.tencentcloudapi.com",
        secret="1234567890:AKIDtest-secret-id:test-secret-key",
        poll_interval_seconds=0.01,
        max_polls=1,
    )

    with pytest.raises(ImageProviderUnavailable):
        await provider.generate(_request())


async def test_model_must_include_name_and_version() -> None:
    async def handler(_request: httpx.Request) -> httpx.Response:
        raise AssertionError("The provider must not be called for an invalid model.")

    with pytest.raises(ImageInputUnsupported):
        await _provider(handler).generate(_request(model="hy-image-v3.5-preview"))


async def test_invalid_secret_is_reported() -> None:
    provider = TencentVodAigcImageProvider(
        client=httpx.AsyncClient(transport=httpx.MockTransport(lambda _request: None)),
        base_url="https://vod.tencentcloudapi.com",
        secret="not-a-valid-secret",
    )

    with pytest.raises(ImageProviderUnavailable):
        await provider.generate(_request())


@pytest.mark.parametrize(
    ("model", "expected_resolution"),
    [
        ("Kling:3.0", "2k"),
        ("Vidu:q2", "2K"),
        ("Hunyuan:3.0", None),
    ],
)
async def test_model_specific_resolution_encoding(
    model: str, expected_resolution: str | None
) -> None:
    captured: dict[str, Any] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.headers["x-tc-action"] == "CreateAigcImageTask":
            captured["config"] = json.loads(request.content)["OutputConfig"]
            return httpx.Response(200, json={"Response": {"TaskId": "task-1"}})
        return httpx.Response(
            200,
            json={
                "Response": {
                    "Status": "FINISH",
                    "AigcImageTask": {
                        "ErrCode": 0,
                        "ErrCodeExt": "",
                        "Output": {"FileInfos": [{"FileUrl": "https://example.test/image.png"}]},
                    },
                }
            },
        )

    await _provider(handler).generate(_request(model=model))

    assert captured["config"].get("Resolution") == expected_resolution


async def test_missing_output_is_invalid() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.headers["x-tc-action"] == "CreateAigcImageTask":
            return httpx.Response(200, json={"Response": {"TaskId": "task-1"}})
        return httpx.Response(
            200,
            json={
                "Response": {
                    "Status": "FINISH",
                    "AigcImageTask": {
                        "ErrCode": 0,
                        "ErrCodeExt": "",
                        "Output": {"FileInfos": []},
                    },
                }
            },
        )

    with pytest.raises(ImageOutputInvalid):
        await _provider(handler).generate(_request())


@pytest.mark.parametrize(
    ("status_code", "expected", "expected_outcome"),
    [
        (400, ImageInputUnsupported, "not_accepted"),
        (401, ImageProviderAuthError, "not_accepted"),
        (402, ImageProviderAccountNotReady, "not_accepted"),
        (403, ImageProviderAuthError, "not_accepted"),
        (408, ImageProviderUnavailable, "unknown"),
        (409, ImageProviderUnavailable, "unknown"),
        (422, ImageInputUnsupported, "not_accepted"),
        (429, ImageProviderRateLimited, "not_accepted"),
        (500, ImageProviderUnavailable, "unknown"),
    ],
)
async def test_submit_http_error_classification(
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
        await provider.submit(_request())

    assert failure.value.submit_outcome == expected_outcome


async def test_submit_network_timeout_is_unknown() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout", request=request)

    with pytest.raises(ImageProviderUnavailable) as failure:
        await _provider(handler).submit(_request())

    assert failure.value.submit_outcome == "unknown"


async def test_submit_invalid_2xx_payload_is_unknown() -> None:
    provider = _provider(lambda _request: httpx.Response(200, json={"Response": {}}))

    with pytest.raises(ImageOutputInvalid) as failure:
        await provider.submit(_request())

    assert failure.value.submit_outcome == "unknown"
