"""MockTransport tests for all 11 free read-only provider probes (M3-3 / Q1=A / Constraint 2)."""

from __future__ import annotations

import json

import httpx
import pytest

from app.adapters.connectors.ssrf import SsrfGuard
from app.application.provider_probes import probe_provider
from app.domain.providers.credentials import PROVIDER_CATALOG, ProviderKey
from app.domain.providers.errors import ProviderCredentialInvalid

_FORBIDDEN_BILLED_SUBSTRINGS = (
    "/chat/completions",
    "/api/generate/submit",
    "/wand/",
    "CreateAigcImageTask",
    "TextToSpeech",
)

_SECRET_LEAK_VALUES = (
    "leak-user@example.com",
    "usr_secret_987654",
    "17276",
    "888.42",
    "1234567890",
    "AKIDleaktest",
    "super-secret-value",
)


class _PublicResolver:
    async def resolve(self, _hostname: str) -> list[str]:
        return ["93.184.216.34"]


class _PrivateResolver:
    async def resolve(self, _hostname: str) -> list[str]:
        return ["127.0.0.1"]


def _sample_secret(provider_key: ProviderKey) -> str:
    if provider_key is ProviderKey.TENCENT_VOD_AIGC:
        return "1234567890:AKIDleaktest:super-secret-value"
    if provider_key is ProviderKey.TENCENT_MPS:
        return "AKIDleaktest:super-secret-value"
    return "sk-super-secret-value"


def _ok_response(provider_key: ProviderKey) -> httpx.Response:
    if provider_key is ProviderKey.SILICONFLOW:
        return httpx.Response(
            200,
            json={
                "code": 20000,
                "status": True,
                "data": {
                    "id": "usr_secret_987654",
                    "email": "leak-user@example.com",
                    "balance": "888.42",
                    "totalBalance": "888.42",
                },
            },
        )
    if provider_key is ProviderKey.ELEVENLABS:
        return httpx.Response(
            200,
            json={
                "user_id": "usr_secret_987654",
                "email": "leak-user@example.com",
                "subscription": {"character_count": 100, "character_limit": 17276},
            },
        )
    if provider_key is ProviderKey.POYO:
        return httpx.Response(
            200,
            json={
                "code": 200,
                "data": {"email": "leak-user@example.com", "credits_amount": 17276},
            },
        )
    if provider_key is ProviderKey.TENCENT_VOD_AIGC:
        return httpx.Response(
            200,
            json={"Response": {"TaskInfoSet": [], "RequestId": "usr_secret_987654"}},
        )
    if provider_key is ProviderKey.TENCENT_MPS:
        return httpx.Response(
            200,
            json={"Response": {"Voices": [], "RequestId": "usr_secret_987654"}},
        )
    return httpx.Response(200, json={"object": "list", "data": []})


def _auth_error_response(provider_key: ProviderKey) -> httpx.Response:
    if provider_key in (ProviderKey.TENCENT_VOD_AIGC, ProviderKey.TENCENT_MPS):
        return httpx.Response(
            200,
            json={
                "Response": {
                    "Error": {
                        "Code": "AuthFailure.SignatureFailure",
                        "Message": "Secret leak-user@example.com AKIDleaktest",
                    }
                }
            },
        )
    return httpx.Response(
        401,
        json={"error": {"message": "Invalid key leak-user@example.com usr_secret_987654"}},
    )


def _assert_not_billed(request: httpx.Request) -> None:
    target = str(request.url) + " " + request.headers.get("x-tc-action", "")
    for forbidden in _FORBIDDEN_BILLED_SUBSTRINGS:
        assert forbidden not in target, f"Probe hit billed endpoint: {forbidden}"


def _assert_sanitized(detail: str) -> None:
    for leaked in _SECRET_LEAK_VALUES:
        assert leaked not in detail, f"Probe leaked sensitive value {leaked!r} in {detail!r}"


@pytest.mark.parametrize("definition", PROVIDER_CATALOG, ids=lambda d: d.key.value)
async def test_all_11_providers_probe_success_sanitized_and_zero_billed_calls(
    definition,
) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        _assert_not_billed(request)
        seen.append(request)
        return _ok_response(definition.key)

    guard = SsrfGuard(resolver=_PublicResolver())
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), trust_env=False) as client:
        outcome = await probe_provider(
            definition.key,
            base_url=definition.default_base_url,
            api_key=_sample_secret(definition.key),
            client=client,
            guard=guard,
        )

    assert len(seen) == 1
    assert outcome.ok is True
    assert outcome.category == "ok"
    _assert_sanitized(outcome.detail)

    req = seen[0]
    if definition.key is ProviderKey.POYO:
        assert req.url.path == "/api/user/balance"
        assert req.headers["authorization"] == "Bearer sk-super-secret-value"
    elif definition.key is ProviderKey.SILICONFLOW:
        assert req.url.path == "/v1/user/info"
    elif definition.key is ProviderKey.ELEVENLABS:
        assert req.url.path == "/v1/user"
        assert req.headers["xi-api-key"] == "sk-super-secret-value"
    elif definition.key is ProviderKey.ANTHROPIC:
        assert req.url.path == "/v1/models"
        assert req.headers["x-api-key"] == "sk-super-secret-value"
    elif definition.key is ProviderKey.TENCENT_VOD_AIGC:
        assert req.method == "POST"
        assert req.headers["x-tc-action"] == "DescribeTasks"
        assert json.loads(req.content) == {"SubAppId": 1234567890, "Limit": 1}
    elif definition.key is ProviderKey.TENCENT_MPS:
        assert req.method == "POST"
        assert req.headers["x-tc-action"] == "DescribeVoices"
        assert json.loads(req.content) == {"VoiceType": "system", "PageSize": 1}
    else:
        assert req.url.path.endswith("/models")


@pytest.mark.parametrize("definition", PROVIDER_CATALOG, ids=lambda d: d.key.value)
async def test_all_11_providers_auth_network_timeout_and_ssrf_blocked(definition) -> None:
    guard = SsrfGuard(resolver=_PublicResolver())

    # 1. Auth error
    def auth_handler(request: httpx.Request) -> httpx.Response:
        _assert_not_billed(request)
        return _auth_error_response(definition.key)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(auth_handler), trust_env=False
    ) as client:
        res = await probe_provider(
            definition.key,
            base_url=definition.default_base_url,
            api_key=_sample_secret(definition.key),
            client=client,
            guard=guard,
        )
    assert res.ok is False
    assert res.category == "auth_error"
    _assert_sanitized(res.detail)

    # 2. Network error
    def network_handler(request: httpx.Request) -> httpx.Response:
        _assert_not_billed(request)
        raise httpx.ConnectError("boom", request=request)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(network_handler), trust_env=False
    ) as client:
        res = await probe_provider(
            definition.key,
            base_url=definition.default_base_url,
            api_key=_sample_secret(definition.key),
            client=client,
            guard=guard,
        )
    assert res.ok is False
    assert res.category == "network_error"
    _assert_sanitized(res.detail)

    # 3. Timeout
    def timeout_handler(request: httpx.Request) -> httpx.Response:
        _assert_not_billed(request)
        raise httpx.ReadTimeout("slow", request=request)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(timeout_handler), trust_env=False
    ) as client:
        res = await probe_provider(
            definition.key,
            base_url=definition.default_base_url,
            api_key=_sample_secret(definition.key),
            client=client,
            guard=guard,
        )
    assert res.ok is False
    assert res.category == "timeout"
    _assert_sanitized(res.detail)

    # 4. SSRF blocked (private IP)
    private_guard = SsrfGuard(resolver=_PrivateResolver())
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: _ok_response(definition.key)),
        trust_env=False,
    ) as client:
        with pytest.raises(ProviderCredentialInvalid):
            await probe_provider(
                definition.key,
                base_url=definition.default_base_url,
                api_key=_sample_secret(definition.key),
                client=client,
                guard=private_guard,
            )


async def test_poyo_404_returns_endpoint_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        _assert_not_billed(request)
        return httpx.Response(404, json={"message": "Not found"})

    guard = SsrfGuard(resolver=_PublicResolver())
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), trust_env=False) as client:
        res = await probe_provider(
            ProviderKey.POYO,
            base_url="https://api.poyo.ai/v1",
            api_key="sk-poyo-test",
            client=client,
            guard=guard,
        )
    assert res.ok is False
    assert res.category == "endpoint_error"
    _assert_sanitized(res.detail)
