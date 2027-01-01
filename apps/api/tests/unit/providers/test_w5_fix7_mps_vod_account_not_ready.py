"""W5-FIX7 unit tests: Tencent MPS/VOD account-not-ready classification and AppId redaction."""

from __future__ import annotations

import logging
from typing import Any

import httpx
import pytest

from app.adapters.connectors.ssrf import SsrfGuard
from app.adapters.providers.tencent_mps_tts import TencentMpsTtsProvider
from app.adapters.providers.tencent_vod_aigc_image import TencentVodAigcImageProvider
from app.observability.logging import REDACTED, redact_text
from app.observability.metrics import METRICS_REGISTRY
from app.ports.image_provider import (
    ImageGenerationRequest,
    ImageProviderAccountNotReady,
    ImageProviderUnavailable,
)
from app.ports.tts_provider import (
    TtsProviderAccountNotReady,
    TtsProviderUnavailable,
    TtsRequest,
)

FAKE_APP_ID = "1301234567"
FAKE_SUB_APP_ID = "1500012345"
MPS_CODE_105_MSG = f"get mps id failed: {FAKE_APP_ID} get mps id failed, code: 105"


class _StaticResolver:
    async def resolve(self, host: str) -> tuple[str, ...]:
        return ("93.184.216.34",)


def _mps_provider(handler: Any) -> TencentMpsTtsProvider:
    return TencentMpsTtsProvider(
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        base_url="https://mps.tencentcloudapi.com",
        secret="AKIDtest-secret-id:test-secret-key",
        guard=SsrfGuard(_StaticResolver()),
    )


def _tts_request(**overrides: Any) -> TtsRequest:
    values: dict[str, Any] = {
        "model": "tts-l1-v3",
        "text": "12 hours insulation",
        "voice": "voice-1",
        "response_format": "mp3",
        "speed": 1.0,
    }
    values.update(overrides)
    return TtsRequest(**values)


def _vod_provider(handler: Any) -> TencentVodAigcImageProvider:
    return TencentVodAigcImageProvider(
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        base_url="https://vod.tencentcloudapi.com",
        secret=f"{FAKE_SUB_APP_ID}:AKIDtest-secret-id:test-secret-key",
        poll_interval_seconds=0.01,
        max_polls=3,
    )


def _image_request(**overrides: Any) -> ImageGenerationRequest:
    values: dict[str, Any] = {
        "model": "OG:image2_high",
        "prompt": "A white thermal bottle on a clean wooden desk.",
        "size": "1024x1024",
        "n": 1,
        "response_format": "url",
        "idempotency_key": "w5fix7-vod-idem",
    }
    values.update(overrides)
    return ImageGenerationRequest(**values)


def _assert_not_ready_log(
    records: list[logging.LogRecord],
    *,
    provider: str,
    operation: str,
    forbidden_ids: tuple[str, ...] = (FAKE_APP_ID, FAKE_SUB_APP_ID),
) -> None:
    matched = [
        rec
        for rec in records
        if getattr(rec, "event", None) == "provider_account_not_ready"
        and rec.levelno == logging.ERROR
        and getattr(rec, "provider", None) == provider
        and getattr(rec, "operation", None) == operation
        and getattr(rec, "error_code", None) == "PROVIDER_ACCOUNT_NOT_READY"
    ]
    assert matched, f"Expected ERROR log for {provider}/{operation} account not ready"
    for rec in matched:
        raw_error = str(getattr(rec, "raw_error", ""))
        formatted = rec.getMessage()
        for fid in forbidden_ids:
            assert fid not in raw_error
            assert fid not in formatted


@pytest.mark.parametrize("error_code", [105, -1, "105"])
async def test_mps_tts_get_mps_id_failed_code_105_error_code_envelope(
    error_code: int | str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    before = METRICS_REGISTRY.provider_account_not_ready_total.get(
        provider="tencent_mps", operation="tts"
    )
    provider = _mps_provider(
        lambda _request: httpx.Response(
            200,
            json={"Response": {"ErrorCode": error_code, "Msg": MPS_CODE_105_MSG}},
        )
    )

    with caplog.at_level(logging.ERROR), pytest.raises(TtsProviderAccountNotReady) as exc_info:
        await provider.synthesize(_tts_request())

    err = exc_info.value
    assert err.code == "PROVIDER_ACCOUNT_NOT_READY"
    assert err.submit_outcome == "not_accepted"
    assert err.allow_fallback is False
    assert FAKE_APP_ID not in str(err)
    assert REDACTED in str(err)
    assert (
        METRICS_REGISTRY.provider_account_not_ready_total.get(
            provider="tencent_mps", operation="tts"
        )
        == before + 1
    )
    _assert_not_ready_log(caplog.records, provider="tencent_mps", operation="tts")


async def test_mps_tts_get_mps_id_failed_provider_error_envelope(
    caplog: pytest.LogCaptureFixture,
) -> None:
    before = METRICS_REGISTRY.provider_account_not_ready_total.get(
        provider="tencent_mps", operation="tts"
    )
    provider = _mps_provider(
        lambda _request: httpx.Response(
            200,
            json={
                "Response": {
                    "Error": {
                        "Code": "FailedOperation",
                        "Message": MPS_CODE_105_MSG,
                    }
                }
            },
        )
    )

    with caplog.at_level(logging.ERROR), pytest.raises(TtsProviderAccountNotReady) as exc_info:
        await provider.synthesize(_tts_request())

    err = exc_info.value
    assert err.code == "PROVIDER_ACCOUNT_NOT_READY"
    assert err.submit_outcome == "not_accepted"
    assert err.allow_fallback is False
    assert FAKE_APP_ID not in str(err)
    assert REDACTED in str(err)
    assert (
        METRICS_REGISTRY.provider_account_not_ready_total.get(
            provider="tencent_mps", operation="tts"
        )
        == before + 1
    )
    _assert_not_ready_log(caplog.records, provider="tencent_mps", operation="tts")


@pytest.mark.parametrize(
    "error_code",
    [
        "FailedOperation.InvalidMpsUser",
        "FailedOperation.InvalidUser",
        "FailedOperation.UserArrears",
        "FailedOperation.AppidOverdue",
        "FailedOperation.CosStatusInavlid",
        "ResourceUnavailable.NoAvailableAccount",
        "ResourceInsufficient",
        "ResourceNotFound.ServiceNotExist",
        "FailedOperation.BalanceInsufficient",
        "ResourceUnavailable.LowBalance",
        "ResourceUnavailable.ServiceNotActivated",
    ],
)
async def test_mps_tts_official_not_ready_and_arrears_error_codes(
    error_code: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    before = METRICS_REGISTRY.provider_account_not_ready_total.get(
        provider="tencent_mps", operation="tts"
    )
    provider = _mps_provider(
        lambda _request: httpx.Response(
            200,
            json={
                "Response": {
                    "Error": {
                        "Code": error_code,
                        "Message": f"account {FAKE_APP_ID} cannot use MPS: {error_code}",
                    }
                }
            },
        )
    )

    with caplog.at_level(logging.ERROR), pytest.raises(TtsProviderAccountNotReady) as exc_info:
        await provider.synthesize(_tts_request())

    err = exc_info.value
    assert err.code == "PROVIDER_ACCOUNT_NOT_READY"
    assert err.submit_outcome == "not_accepted"
    assert err.allow_fallback is False
    assert FAKE_APP_ID not in str(err)
    assert (
        METRICS_REGISTRY.provider_account_not_ready_total.get(
            provider="tencent_mps", operation="tts"
        )
        == before + 1
    )
    _assert_not_ready_log(caplog.records, provider="tencent_mps", operation="tts")


@pytest.mark.parametrize(
    "error_code",
    [
        "FailedOperation.NetWorkError",
        "FailedOperation.VendorTimeout",
        "FailedOperation.TaskNotFound",
    ],
)
async def test_mps_tts_transient_failed_operation_remains_unknown(
    error_code: str,
) -> None:
    before = METRICS_REGISTRY.provider_account_not_ready_total.get(
        provider="tencent_mps", operation="tts"
    )
    provider = _mps_provider(
        lambda _request: httpx.Response(
            200,
            json={
                "Response": {
                    "Error": {
                        "Code": error_code,
                        "Message": f"temporary error {error_code}",
                    }
                }
            },
        )
    )

    with pytest.raises(TtsProviderUnavailable) as exc_info:
        await provider.synthesize(_tts_request())

    assert not isinstance(exc_info.value, TtsProviderAccountNotReady)
    assert exc_info.value.submit_outcome == "unknown"
    assert (
        METRICS_REGISTRY.provider_account_not_ready_total.get(
            provider="tencent_mps", operation="tts"
        )
        == before
    )


@pytest.mark.parametrize(
    "payload",
    [
        (402, {"Response": {"Error": {"Code": "Failure", "Message": f"appid={FAKE_APP_ID} unpaid"}}}),
        (200, {"Response": {"ErrorCode": -1, "Msg": f"insufficient balance for {FAKE_APP_ID}"}}),
        (200, {"Response": {"ErrorCode": -1, "Msg": f"quota exceeded for {FAKE_APP_ID}"}}),
        (200, {"Response": {"ErrorCode": -1, "Msg": f"账户欠费: {FAKE_APP_ID}"}}),
        (200, {"Response": {"ErrorCode": -1, "Msg": f"服务未开通: {FAKE_APP_ID}"}}),
    ],
)
async def test_mps_tts_402_and_error_code_balance_classified_as_account_not_ready(
    payload: tuple[int, dict[str, Any]],
    caplog: pytest.LogCaptureFixture,
) -> None:
    status_code, body = payload
    before = METRICS_REGISTRY.provider_account_not_ready_total.get(
        provider="tencent_mps", operation="tts"
    )
    provider = _mps_provider(lambda _request: httpx.Response(status_code, json=body))

    with caplog.at_level(logging.ERROR), pytest.raises(TtsProviderAccountNotReady) as exc_info:
        await provider.synthesize(_tts_request())

    err = exc_info.value
    assert err.code == "PROVIDER_ACCOUNT_NOT_READY"
    assert err.submit_outcome == "not_accepted"
    assert err.allow_fallback is False
    assert FAKE_APP_ID not in str(err)
    assert (
        METRICS_REGISTRY.provider_account_not_ready_total.get(
            provider="tencent_mps", operation="tts"
        )
        == before + 1
    )
    _assert_not_ready_log(caplog.records, provider="tencent_mps", operation="tts")


async def test_vod_aigc_image_402_classified_as_account_not_ready(
    caplog: pytest.LogCaptureFixture,
) -> None:
    before = METRICS_REGISTRY.provider_account_not_ready_total.get(
        provider="tencent_vod_aigc", operation="image"
    )
    provider = _vod_provider(
        lambda _request: httpx.Response(
            402,
            json={
                "Response": {
                    "Error": {
                        "Code": "PaymentRequired",
                        "Message": f"SubAppId={FAKE_SUB_APP_ID} account balance insufficient",
                    }
                }
            },
        )
    )

    with caplog.at_level(logging.ERROR), pytest.raises(ImageProviderAccountNotReady) as exc_info:
        await provider.submit(_image_request())

    err = exc_info.value
    assert err.code == "PROVIDER_ACCOUNT_NOT_READY"
    assert err.submit_outcome == "not_accepted"
    assert err.allow_fallback is False
    assert FAKE_SUB_APP_ID not in str(err)
    assert (
        METRICS_REGISTRY.provider_account_not_ready_total.get(
            provider="tencent_vod_aigc", operation="image"
        )
        == before + 1
    )
    _assert_not_ready_log(caplog.records, provider="tencent_vod_aigc", operation="image")


@pytest.mark.parametrize(
    "error_code",
    [
        "FailedOperation.InvalidVodUser",
        "FailedOperation.InvalidAccount",
        "FailedOperation.UserStatusInavlid",
        "FailedOperation.NoPrivileges",
        "ResourceNotFound.ServiceNotExist",
        "ResourceInsufficient",
        "ResourceUnavailable",
        "ResourceUnavailable.NoAvailableAccount",
        "LimitExceeded.Quota",
        "FailedOperation.BalanceInsufficient",
    ],
)
async def test_vod_aigc_image_provider_error_not_ready_codes(
    error_code: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    before = METRICS_REGISTRY.provider_account_not_ready_total.get(
        provider="tencent_vod_aigc", operation="image"
    )
    provider = _vod_provider(
        lambda _request: httpx.Response(
            200,
            json={
                "Response": {
                    "Error": {
                        "Code": error_code,
                        "Message": f"SubAppId: {FAKE_SUB_APP_ID} rejected: {error_code}",
                    }
                }
            },
        )
    )

    with caplog.at_level(logging.ERROR), pytest.raises(ImageProviderAccountNotReady) as exc_info:
        await provider.submit(_image_request())

    err = exc_info.value
    assert err.code == "PROVIDER_ACCOUNT_NOT_READY"
    assert err.submit_outcome == "not_accepted"
    assert err.allow_fallback is False
    assert FAKE_SUB_APP_ID not in str(err)
    assert (
        METRICS_REGISTRY.provider_account_not_ready_total.get(
            provider="tencent_vod_aigc", operation="image"
        )
        == before + 1
    )
    _assert_not_ready_log(caplog.records, provider="tencent_vod_aigc", operation="image")


@pytest.mark.parametrize(
    "err_code_ext",
    [
        "ResourceInsufficient",
        "FailedOperation.UserStatusInavlid",
        "FailedOperation.InvalidVodUser",
        "LimitExceeded.Quota",
        "InsufficientBalance",
    ],
)
async def test_vod_aigc_image_task_error_not_ready_codes(
    err_code_ext: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    before = METRICS_REGISTRY.provider_account_not_ready_total.get(
        provider="tencent_vod_aigc", operation="image"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.headers["x-tc-action"] == "CreateAigcImageTask":
            return httpx.Response(200, json={"Response": {"TaskId": "task-w5fix7"}})
        return httpx.Response(
            200,
            json={
                "Response": {
                    "Status": "FINISH",
                    "AigcImageTask": {
                        "ErrCode": 1,
                        "ErrCodeExt": err_code_ext,
                        "Message": f"SubAppId={FAKE_SUB_APP_ID} failed: {err_code_ext}",
                    },
                }
            },
        )

    with caplog.at_level(logging.ERROR), pytest.raises(ImageProviderAccountNotReady) as exc_info:
        await _vod_provider(handler).generate(_image_request())

    err = exc_info.value
    assert err.code == "PROVIDER_ACCOUNT_NOT_READY"
    assert err.submit_outcome == "not_accepted"
    assert err.allow_fallback is False
    assert FAKE_SUB_APP_ID not in str(err)
    assert (
        METRICS_REGISTRY.provider_account_not_ready_total.get(
            provider="tencent_vod_aigc", operation="image"
        )
        == before + 1
    )
    _assert_not_ready_log(caplog.records, provider="tencent_vod_aigc", operation="image")


@pytest.mark.parametrize(
    "error_code",
    [
        "FailedOperation.NetWorkError",
        "ResourceUnavailable.MasterPlaylist",
    ],
)
async def test_vod_aigc_image_unrelated_resource_errors_not_misclassified(
    error_code: str,
) -> None:
    before = METRICS_REGISTRY.provider_account_not_ready_total.get(
        provider="tencent_vod_aigc", operation="image"
    )
    provider = _vod_provider(
        lambda _request: httpx.Response(
            200,
            json={
                "Response": {
                    "Error": {
                        "Code": error_code,
                        "Message": f"unrelated error {error_code}",
                    }
                }
            },
        )
    )

    with pytest.raises(ImageProviderUnavailable) as exc_info:
        await provider.submit(_image_request())

    assert not isinstance(exc_info.value, ImageProviderAccountNotReady)
    assert exc_info.value.submit_outcome == "unknown"
    assert (
        METRICS_REGISTRY.provider_account_not_ready_total.get(
            provider="tencent_vod_aigc", operation="image"
        )
        == before
    )


def test_redact_text_redacts_tencent_appid_and_subappid() -> None:
    redacted_mps = redact_text(MPS_CODE_105_MSG)
    assert FAKE_APP_ID not in redacted_mps
    assert REDACTED in redacted_mps
    assert "code: 105" in redacted_mps

    redacted_kv = redact_text(f"appid={FAKE_APP_ID} SubAppId: {FAKE_SUB_APP_ID}")
    assert FAKE_APP_ID not in redacted_kv
    assert FAKE_SUB_APP_ID not in redacted_kv
    assert redacted_kv.count(REDACTED) == 2
