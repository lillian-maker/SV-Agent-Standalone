"""W5-FIX6 unit regression tests: TokenHub HTTP 402 classification, seller messages, and text model IDs."""

from __future__ import annotations

import logging
from typing import Any
from unittest.mock import MagicMock

import httpx
import pytest
from pydantic import SecretStr

from app.adapters.providers.tokenhub_text import TokenHubTextProvider
from app.adapters.providers.tokenhub_video import TokenHubVideoProvider
from app.application.platform_credentials import PlatformCredentialService
from app.application.provider_credentials import ProviderCredentialService
from app.domain.billing.price_card import get_default_price_card_registry
from app.domain.providers.credentials import ProviderKey, provider_definition
from app.domain.providers.model_routes import model_route
from app.domain.sage_contracts.error_codes import (
    ERROR_CODE_MAPPINGS,
    GENERIC_SELLER_ERROR_MESSAGE,
    seller_user_message,
)
from app.observability.metrics import METRICS_REGISTRY
from app.ports.text_provider import TextGenerationRequest, TextProviderAccountNotReady
from app.ports.video_provider import VideoGenerationRequest, VideoProviderAccountNotReady
from app.settings import Settings

_TOKENHUB_402_NO_FREE_QUOTA_AND_POSTPAID = (
    "No free trial quota is available for the service and postpaid billing is not enabled, "
    "so the service cannot be accessed. Please go to Console > Online Inference Service to "
    "enable postpaid billing. See: https://console.cloud.tencent.com/tokenhub/inference"
)
_TOKENHUB_402_POSTPAID_ONLY = (
    "Postpaid billing is not enabled for this service. Please enable postpaid billing at "
    "https://console.cloud.tencent.com/tokenhub/inference"
)


def _video_provider(message: str) -> TokenHubVideoProvider:
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _request: httpx.Response(402, json={"error": {"message": message}})
        )
    )
    return TokenHubVideoProvider(
        client=client,
        base_url="https://tokenhub.tencentmaas.com/v1",
        api_key="sk-test-tokenhub",
    )


def _text_provider(message: str) -> TokenHubTextProvider:
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _request: httpx.Response(402, json={"error": {"message": message}})
        )
    )
    return TokenHubTextProvider(
        client=client,
        base_url="https://tokenhub.tencentmaas.com/v1",
        api_key="sk-test-tokenhub",
    )


@pytest.mark.parametrize(
    "raw_message",
    [
        _TOKENHUB_402_NO_FREE_QUOTA_AND_POSTPAID,
        _TOKENHUB_402_POSTPAID_ONLY,
    ],
)
async def test_tokenhub_video_402_classified_as_provider_account_not_ready(
    raw_message: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    before = METRICS_REGISTRY.provider_account_not_ready_total.get(
        provider="tokenhub", operation="video"
    )
    provider = _video_provider(raw_message)
    request = VideoGenerationRequest(
        model="minimax-video-h3",
        prompt="A compact thermal bottle on a wooden desk.",
        duration_seconds=5,
        resolution="768P",
        aspect_ratio="9:16",
        idempotency_key="w5fix6-vid-402",
    )

    with caplog.at_level(logging.ERROR), pytest.raises(VideoProviderAccountNotReady) as exc_info:
        await provider.submit(request)

    err = exc_info.value
    assert err.code == "PROVIDER_ACCOUNT_NOT_READY"
    assert err.submit_outcome == "not_accepted"
    assert err.allow_fallback is False
    after = METRICS_REGISTRY.provider_account_not_ready_total.get(
        provider="tokenhub", operation="video"
    )
    assert after == before + 1
    assert any(
        getattr(rec, "event", None) == "provider_account_not_ready"
        and rec.levelno == logging.ERROR
        for rec in caplog.records
    )


@pytest.mark.parametrize(
    "raw_message",
    [
        _TOKENHUB_402_NO_FREE_QUOTA_AND_POSTPAID,
        _TOKENHUB_402_POSTPAID_ONLY,
    ],
)
async def test_tokenhub_text_402_classified_as_provider_account_not_ready(
    raw_message: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    before = METRICS_REGISTRY.provider_account_not_ready_total.get(
        provider="tokenhub", operation="text"
    )
    provider = _text_provider(raw_message)
    request = TextGenerationRequest(
        model="deepseek-v4.1-flash",
        system_prompt="Return JSON.",
        user_prompt="Hello",
    )

    with caplog.at_level(logging.ERROR), pytest.raises(TextProviderAccountNotReady) as exc_info:
        await provider.generate(request)

    err = exc_info.value
    assert err.code == "PROVIDER_ACCOUNT_NOT_READY"
    assert err.submit_outcome == "not_accepted"
    assert err.allow_fallback is False
    after = METRICS_REGISTRY.provider_account_not_ready_total.get(
        provider="tokenhub", operation="text"
    )
    assert after == before + 1
    assert any(
        getattr(rec, "event", None) == "provider_account_not_ready"
        and rec.levelno == logging.ERROR
        for rec in caplog.records
    )


def test_provider_account_not_ready_mapping_and_seller_message() -> None:
    mapping = ERROR_CODE_MAPPINGS["PROVIDER_ACCOUNT_NOT_READY"]
    assert mapping.default_http_status == 503
    assert mapping.is_gap is True
    assert mapping.soul_code is None

    msg = seller_user_message("PROVIDER_ACCOUNT_NOT_READY")
    assert msg == "服务暂不可用，请稍后重试；如问题持续，请联系支持。"
    for misleading_term in ("额度", "充值", "余额", "点数不足", "https://", "http://", "/Users/"):
        assert misleading_term not in msg

    assert seller_user_message("TOTALLY_UNKNOWN_CODE_XYZ") == GENERIC_SELLER_ERROR_MESSAGE
    assert seller_user_message(None) == GENERIC_SELLER_ERROR_MESSAGE


def test_tokenhub_default_text_model_candidates_and_env_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("REM_TOKENHUB_TEXT_MODEL", raising=False)
    monkeypatch.delenv("REM_TOKENHUB_MODEL", raising=False)

    tokenhub_def = provider_definition(ProviderKey.TOKENHUB)
    assert tokenhub_def.default_model == "deepseek-v4.1-flash"
    assert "deepseek-v4.1-flash" in tokenhub_def.candidate_models
    assert "deepseek-v4.1-flash-1214" in tokenhub_def.candidate_models
    assert "deepseek-v4-flash" not in tokenhub_def.candidate_models

    for role in ("text.generate", "script.generate"):
        route = model_route(role)
        assert route.candidates[0].provider_key is ProviderKey.VOD
        assert route.candidates[0].model == "gpt-5.5"
        assert route.candidates[1].provider_key is ProviderKey.TOKENHUB
        assert route.candidates[1].model == "deepseek-v4.1-flash"

    # Override via REM_TOKENHUB_TEXT_MODEL takes precedence over REM_TOKENHUB_MODEL
    monkeypatch.setenv("REM_TOKENHUB_MODEL", "glm-5.2")
    monkeypatch.setenv("REM_TOKENHUB_TEXT_MODEL", "deepseek-v4.1-flash-1214")
    for role in ("text.generate", "script.generate"):
        route = model_route(role)
        assert route.candidates[0].model == "gpt-5.5"
        assert route.candidates[1].model == "deepseek-v4.1-flash-1214"

    # Fallback to REM_TOKENHUB_MODEL when REM_TOKENHUB_TEXT_MODEL is unset
    monkeypatch.delenv("REM_TOKENHUB_TEXT_MODEL", raising=False)
    for role in ("text.generate", "script.generate"):
        route = model_route(role)
        assert route.candidates[0].model == "gpt-5.5"
        assert route.candidates[1].model == "glm-5.2"

    # Explicit environment mapping argument overrides process env
    env_route = model_route("text.generate", environment={"REM_TOKENHUB_TEXT_MODEL": "kimi-k3"})
    assert env_route.candidates[1].model == "kimi-k3"


async def test_platform_and_provider_credentials_env_model_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("REM_PLATFORM_MANAGED_TOKENHUB_MODEL", raising=False)
    monkeypatch.delenv("REM_TOKENHUB_TEXT_MODEL", raising=False)
    monkeypatch.delenv("REM_TOKENHUB_MODEL", raising=False)

    mock_session = MagicMock()
    mock_repo = MagicMock()

    async def _no_row(_key: str) -> Any:
        return None

    mock_repo.get = _no_row
    cfg = Settings(
        platform_managed_credentials_enabled=True,
        platform_managed_tokenhub_api_key=SecretStr("sk-plat-test-key"),
    )

    async def _enabled(*, cfg: Settings | None = None) -> tuple[bool, str]:
        return True, "env"

    monkeypatch.setattr(
        "app.application.platform_credentials.is_platform_managed_credentials_enabled",
        _enabled,
    )

    svc = PlatformCredentialService(mock_session, cipher=None, environment={}, cfg=cfg)
    svc._repo = mock_repo
    cred_default = await svc.resolve(ProviderKey.TOKENHUB)
    assert cred_default is not None
    assert cred_default.model == "deepseek-v4.1-flash"

    # REM_TOKENHUB_MODEL override
    svc_model = PlatformCredentialService(
        mock_session,
        cipher=None,
        environment={"REM_TOKENHUB_MODEL": "deepseek-v4.1-flash-1214"},
        cfg=cfg,
    )
    svc_model._repo = mock_repo
    cred_model = await svc_model.resolve(ProviderKey.TOKENHUB)
    assert cred_model is not None
    assert cred_model.model == "deepseek-v4.1-flash-1214"

    # REM_TOKENHUB_TEXT_MODEL overrides REM_TOKENHUB_MODEL
    svc_text = PlatformCredentialService(
        mock_session,
        cipher=None,
        environment={
            "REM_TOKENHUB_MODEL": "glm-5.2",
            "REM_TOKENHUB_TEXT_MODEL": "deepseek-v4.1-flash-1214",
        },
        cfg=cfg,
    )
    svc_text._repo = mock_repo
    cred_text = await svc_text.resolve(ProviderKey.TOKENHUB)
    assert cred_text is not None
    assert cred_text.model == "deepseek-v4.1-flash-1214"

    # REM_PLATFORM_MANAGED_TOKENHUB_MODEL has highest env priority
    svc_plat = PlatformCredentialService(
        mock_session,
        cipher=None,
        environment={
            "REM_TOKENHUB_TEXT_MODEL": "glm-5.2",
            "REM_PLATFORM_MANAGED_TOKENHUB_MODEL": "deepseek-v4.1-flash-1214",
        },
        cfg=cfg,
    )
    svc_plat._repo = mock_repo
    cred_plat = await svc_plat.resolve(ProviderKey.TOKENHUB)
    assert cred_plat is not None
    assert cred_plat.model == "deepseek-v4.1-flash-1214"

    # Tenant ProviderCredentialService env fallback prefers REM_TOKENHUB_TEXT_MODEL
    tenant_svc = ProviderCredentialService(
        mock_session,
        cipher=None,
        environment={
            "REM_TOKENHUB_API_KEY": "sk-tenant-env",
            "REM_TOKENHUB_MODEL": "glm-5.2",
            "REM_TOKENHUB_TEXT_MODEL": "deepseek-v4.1-flash-1214",
        },
    )
    env_cred = tenant_svc._environment_credential(provider_definition(ProviderKey.TOKENHUB))
    assert env_cred is not None
    assert env_cred.model == "deepseek-v4.1-flash-1214"


def test_synthetic_price_cards_include_new_and_legacy_deepseek_models() -> None:
    registry = get_default_price_card_registry()
    for version in ("synthetic-2026-12-v1", "synthetic-2026-12-v2"):
        for model_id in (
            "deepseek-v4.1-flash",
            "deepseek-v4.1-flash-1214",
            "deepseek-v4-flash",
        ):
            quote = registry.quote(
                operation="text",
                model=model_id,
                units={"prompt_tokens": 1000, "completion_tokens": 1000},
                version=version,
            )
            assert quote.currency == "CNY"
            assert quote.estimated_cost_cny > 0
