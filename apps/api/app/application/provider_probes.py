"""Free, read-only, sanitized probes for all 11 providers (M3-3 / Q1=A).

Strict invariants:
- NEVER calls any billed generation endpoint (no CreateAigcImageTask, no
  TextToSpeech, no /api/generate/submit, no /chat/completions, no /wand/).
- Every outbound request goes through `open_public_stream` (SSRF guard,
  `max_redirects=0`, bounded timeout, caller client has `trust_env=False`).
- Every response detail is a FIXED Chinese classification string — upstream raw
  response bodies, emails, account IDs, SubAppIds, and balance numbers are NEVER
  returned or persisted.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal
from urllib.parse import urlparse

import httpx

from app.adapters.connectors.ssrf import (
    SourceFetchBlocked,
    SourceTooManyRedirects,
    SsrfGuard,
    open_public_stream,
)
from app.adapters.providers.tencent_cloud import (
    TencentCloudCredentials,
    tencent_cloud_headers,
)
from app.domain.providers.credentials import (
    ProviderKey,
    parse_tencent_mps_secret,
    parse_tencent_vod_aigc_secret,
)
from app.domain.providers.errors import ProviderCredentialInvalid

ProbeCategory = Literal[
    "ok",
    "auth_error",
    "rate_limited",
    "quota_exceeded",
    "timeout",
    "network_error",
    "endpoint_error",
    "unsupported",
]

_MAX_PROBE_BODY_BYTES = 64 * 1024

_DETAIL_AUTH_ERROR = "凭据无效、格式不正确或权限不足，请检查密钥配置后重试。"
_DETAIL_RATE_LIMITED = "服务商触发频控限流，请稍后再试。"
_DETAIL_QUOTA_EXCEEDED = "服务商账户余额或可用配额不足，请检查账号额度。"
_DETAIL_TIMEOUT = "探活请求超时，请检查接口地址与网络连通性后重试。"
_DETAIL_NETWORK_ERROR = "无法连接到服务商接口，请检查网络或接口地址。"
_DETAIL_ENDPOINT_ERROR = "服务商返回异常状态或非预期响应，请核对接口地址与服务状态。"
_DETAIL_UNSUPPORTED = "该服务商暂不支持免费只读探活，请按指引手工验证。"

_DETAIL_OK_MODELS = "凭据有效，已连通并读取可用模型目录（不代表生成余额或配额充足）。"
_DETAIL_OK_VOD = "凭据有效，腾讯云 VOD 签名与 SubAppId 可访问（不代表 AIGC 出图额度充足）。"
_DETAIL_OK_MPS = (
    "凭据有效，腾讯云 MPS 签名与只读音色目录可访问（不代表 TTS-L1 余额或自定义音色兼容）。"
)
_DETAIL_OK_SILICONFLOW = "凭据有效，已通过只读账户信息校验（不代表目标模型额度充足）。"
_DETAIL_OK_ELEVENLABS = "凭据有效，已通过只读订阅信息校验（不代表目标音色已授权）。"
_DETAIL_OK_POYO = "凭据有效，已通过只读余额接口连通性校验（不代表单个生成模型在线）。"


@dataclass(frozen=True, slots=True)
class ProbeSpec:
    supported: bool
    proof_scope: str
    manual_verification_hint: str | None = None


@dataclass(frozen=True, slots=True)
class ProbeOutcome:
    provider_key: str
    ok: bool
    category: ProbeCategory
    detail: str
    checked_at: datetime
    proof_scope: str


PROBE_SPECS: dict[ProviderKey, ProbeSpec] = {
    ProviderKey.TOKENHUB: ProbeSpec(
        supported=True,
        proof_scope="免费 GET /models：验证凭据有效与模型目录可读（不证明视频或生成额度）。",
    ),
    ProviderKey.VOD: ProbeSpec(
        supported=True,
        proof_scope="免费 GET /models：验证凭据有效与模型目录可读（不证明生成额度）。",
    ),
    ProviderKey.DEEPSEEK: ProbeSpec(
        supported=True,
        proof_scope="免费 GET /models：验证凭据有效与模型列表可读（不证明账户余额）。",
    ),
    ProviderKey.OPENAI: ProbeSpec(
        supported=True,
        proof_scope="免费 GET /models：验证凭据有效与可见模型（不证明计费额度）。",
    ),
    ProviderKey.ANTHROPIC: ProbeSpec(
        supported=True,
        proof_scope="免费 GET /v1/models：验证凭据有效与可见模型（不证明计费额度）。",
    ),
    ProviderKey.TENCENT_VOD_AIGC: ProbeSpec(
        supported=True,
        proof_scope=(
            "免费只读 DescribeTasks（Limit=1）：验证 TC3 签名与 SubAppId 可访问"
            "（不证明 AIGC 出图额度或模型已开通）。"
        ),
    ),
    ProviderKey.TENCENT_MPS: ProbeSpec(
        supported=True,
        proof_scope=(
            "免费只读 DescribeVoices（PageSize=1）：验证 TC3 签名有效"
            "（不证明 TTS-L1 余额或自定义音色兼容）。"
        ),
    ),
    ProviderKey.SEEDANCE: ProbeSpec(
        supported=True,
        proof_scope="免费 GET /models（火山方舟）：验证凭据有效与可见模型版本（不证明视频额度）。",
    ),
    ProviderKey.SILICONFLOW: ProbeSpec(
        supported=True,
        proof_scope="免费只读 GET /user/info：验证凭据有效与账户状态（不透传邮箱或余额，不证明模型权限）。",
    ),
    ProviderKey.ELEVENLABS: ProbeSpec(
        supported=True,
        proof_scope="免费只读 GET /user：验证 xi-api-key 与订阅可读（不透传账号或额度，不消耗字符）。",
    ),
    ProviderKey.POYO: ProbeSpec(
        supported=True,
        proof_scope=(
            "免费只读 GET /api/user/balance：验证凭据与余额接口连通"
            "（不透传邮箱或积分；返回 404 时按端点异常提示）。"
        ),
        manual_verification_hint="若私有网关未暴露 /api/user/balance，请在供应商控制台核对 Key 状态与积分。",
    ),
}


def probe_spec(provider_key: ProviderKey) -> ProbeSpec:
    return PROBE_SPECS[provider_key]


def _outcome(
    provider_key: ProviderKey,
    category: ProbeCategory,
    detail: str,
) -> ProbeOutcome:
    return ProbeOutcome(
        provider_key=provider_key.value,
        ok=category == "ok",
        category=category,
        detail=detail,
        checked_at=datetime.now(UTC),
        proof_scope=probe_spec(provider_key).proof_scope,
    )


def _classify_http_status(status_code: int) -> ProbeCategory:
    if status_code in (401, 403):
        return "auth_error"
    if status_code == 402:
        return "quota_exceeded"
    if status_code == 429:
        return "rate_limited"
    return "endpoint_error"


def _detail_for_category(category: ProbeCategory) -> str:
    return {
        "ok": _DETAIL_OK_MODELS,
        "auth_error": _DETAIL_AUTH_ERROR,
        "rate_limited": _DETAIL_RATE_LIMITED,
        "quota_exceeded": _DETAIL_QUOTA_EXCEEDED,
        "timeout": _DETAIL_TIMEOUT,
        "network_error": _DETAIL_NETWORK_ERROR,
        "endpoint_error": _DETAIL_ENDPOINT_ERROR,
        "unsupported": _DETAIL_UNSUPPORTED,
    }[category]


def _classify_tc3_error_code(code: str | None) -> ProbeCategory:
    normalized = (code or "").lower()
    if any(
        token in normalized
        for token in ("authfailure", "unauthorized", "forbidden", "invalidcredential", "signature")
    ):
        return "auth_error"
    if any(token in normalized for token in ("requestlimit", "throttl")):
        return "rate_limited"
    if any(token in normalized for token in ("insufficient", "resourceunavailable", "balance", "quota")):
        return "quota_exceeded"
    return "endpoint_error"


async def _read_bounded_json(response: httpx.Response) -> dict[str, object] | None:
    buf = bytearray()
    async for chunk in response.aiter_bytes(chunk_size=16384):
        buf.extend(chunk)
        if len(buf) > _MAX_PROBE_BODY_BYTES:
            return None
    if not buf:
        return {}
    try:
        parsed = json.loads(buf.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _poyo_balance_url(validated_base_url: str) -> str:
    stripped = validated_base_url.rstrip("/").removesuffix("/v1")
    return f"{stripped}/api/user/balance"


async def probe_provider(
    provider_key: ProviderKey,
    *,
    base_url: str,
    api_key: str,
    client: httpx.AsyncClient,
    guard: SsrfGuard,
    timeout_seconds: float = 10.0,
    allow_private_base_urls: bool = False,
) -> ProbeOutcome:
    """Execute a free, read-only, sanitized probe for the specified provider."""
    spec = probe_spec(provider_key)
    if not spec.supported:
        return _outcome(provider_key, "unsupported", _DETAIL_UNSUPPORTED)

    timeout = httpx.Timeout(timeout_seconds, connect=min(5.0, timeout_seconds))

    if provider_key is ProviderKey.TENCENT_VOD_AIGC:
        return await _probe_tencent_vod_aigc(
            provider_key,
            base_url=base_url,
            secret=api_key,
            client=client,
            guard=guard,
            timeout=timeout,
            allow_private=allow_private_base_urls,
        )
    if provider_key is ProviderKey.TENCENT_MPS:
        return await _probe_tencent_mps(
            provider_key,
            base_url=base_url,
            secret=api_key,
            client=client,
            guard=guard,
            timeout=timeout,
            allow_private=allow_private_base_urls,
        )

    url: str
    headers: dict[str, str]
    ok_detail: str
    require_json_dict = False
    check_poyo_code = False
    check_siliconflow_code = False

    if provider_key is ProviderKey.ANTHROPIC:
        url = f"{base_url.rstrip('/')}/v1/models"
        headers = {"x-api-key": api_key, "anthropic-version": "2023-06-01"}
        ok_detail = _DETAIL_OK_MODELS
    elif provider_key is ProviderKey.SILICONFLOW:
        url = f"{base_url.rstrip('/')}/user/info"
        headers = {"Authorization": f"Bearer {api_key}"}
        ok_detail = _DETAIL_OK_SILICONFLOW
        require_json_dict = True
        check_siliconflow_code = True
    elif provider_key is ProviderKey.ELEVENLABS:
        url = f"{base_url.rstrip('/')}/user"
        headers = {"xi-api-key": api_key}
        ok_detail = _DETAIL_OK_ELEVENLABS
        require_json_dict = True
    elif provider_key is ProviderKey.POYO:
        url = _poyo_balance_url(base_url)
        headers = {"Authorization": f"Bearer {api_key}"}
        ok_detail = _DETAIL_OK_POYO
        require_json_dict = True
        check_poyo_code = True
    else:
        # tokenhub, vod, deepseek, openai, seedance
        url = f"{base_url.rstrip('/')}/models"
        headers = {"Authorization": f"Bearer {api_key}"}
        ok_detail = _DETAIL_OK_MODELS

    try:
        async with open_public_stream(
            client,
            guard,
            url,
            method="GET",
            max_redirects=0,
            timeout=timeout,
            headers=headers,
            allow_query=False,
            allow_private=allow_private_base_urls,
            allow_custom_port=allow_private_base_urls,
        ) as (response, _validated):
            status_code = response.status_code
            payload = await _read_bounded_json(response) if require_json_dict and status_code < 400 else None
    except (SourceFetchBlocked, SourceTooManyRedirects) as exc:
        raise ProviderCredentialInvalid(
            "Provider base URL is blocked by the outbound network safety policy."
        ) from exc
    except httpx.TimeoutException:
        return _outcome(provider_key, "timeout", _DETAIL_TIMEOUT)
    except httpx.RequestError:
        return _outcome(provider_key, "network_error", _DETAIL_NETWORK_ERROR)

    if status_code >= 400:
        category = _classify_http_status(status_code)
        return _outcome(provider_key, category, _detail_for_category(category))

    if require_json_dict:
        if payload is None:
            return _outcome(provider_key, "endpoint_error", _DETAIL_ENDPOINT_ERROR)
        if check_siliconflow_code:
            sf_status = payload.get("status")
            sf_code = payload.get("code")
            if sf_status is False or (isinstance(sf_code, int) and sf_code not in (0, 200, 20000)):
                cat: ProbeCategory = "auth_error" if sf_code in (401, 403, 30001) else "endpoint_error"
                return _outcome(provider_key, cat, _detail_for_category(cat))
        if check_poyo_code:
            poyo_code = payload.get("code")
            if isinstance(poyo_code, int) and poyo_code != 200:
                cat = _classify_http_status(poyo_code)
                return _outcome(provider_key, cat, _detail_for_category(cat))

    return _outcome(provider_key, "ok", ok_detail)


async def _probe_tencent_vod_aigc(
    provider_key: ProviderKey,
    *,
    base_url: str,
    secret: str,
    client: httpx.AsyncClient,
    guard: SsrfGuard,
    timeout: httpx.Timeout,
    allow_private: bool,
) -> ProbeOutcome:
    try:
        sub_app_id, secret_id, secret_key = parse_tencent_vod_aigc_secret(secret)
    except ProviderCredentialInvalid:
        return _outcome(provider_key, "auth_error", _DETAIL_AUTH_ERROR)

    normalized = base_url.rstrip("/")
    parsed = urlparse(normalized)
    host = parsed.netloc
    canonical_uri = parsed.path or "/"
    request_url = f"{normalized}/" if canonical_uri == "/" else normalized
    body = json.dumps(
        {"SubAppId": sub_app_id, "Limit": 1},
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    headers = tencent_cloud_headers(
        credentials=TencentCloudCredentials(secret_id=secret_id, secret_key=secret_key),
        service="vod",
        host=host,
        action="DescribeTasks",
        payload=body,
        version="2018-07-17",
        canonical_uri=canonical_uri,
    )
    return await _execute_tc3_probe(
        provider_key,
        request_url=request_url,
        body=body,
        headers=headers,
        client=client,
        guard=guard,
        timeout=timeout,
        allow_private=allow_private,
        ok_detail=_DETAIL_OK_VOD,
    )


async def _probe_tencent_mps(
    provider_key: ProviderKey,
    *,
    base_url: str,
    secret: str,
    client: httpx.AsyncClient,
    guard: SsrfGuard,
    timeout: httpx.Timeout,
    allow_private: bool,
) -> ProbeOutcome:
    try:
        secret_id, secret_key = parse_tencent_mps_secret(secret)
    except ProviderCredentialInvalid:
        return _outcome(provider_key, "auth_error", _DETAIL_AUTH_ERROR)

    normalized = base_url.rstrip("/")
    parsed = urlparse(normalized)
    host = parsed.netloc
    canonical_uri = parsed.path or "/"
    request_url = f"{normalized}/" if canonical_uri == "/" else normalized
    body = json.dumps(
        {"VoiceType": "system", "PageSize": 1},
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    headers = tencent_cloud_headers(
        credentials=TencentCloudCredentials(secret_id=secret_id, secret_key=secret_key),
        service="mps",
        host=host,
        action="DescribeVoices",
        payload=body,
        version="2019-06-12",
        canonical_uri=canonical_uri,
    )
    return await _execute_tc3_probe(
        provider_key,
        request_url=request_url,
        body=body,
        headers=headers,
        client=client,
        guard=guard,
        timeout=timeout,
        allow_private=allow_private,
        ok_detail=_DETAIL_OK_MPS,
    )


async def _execute_tc3_probe(
    provider_key: ProviderKey,
    *,
    request_url: str,
    body: bytes,
    headers: dict[str, str],
    client: httpx.AsyncClient,
    guard: SsrfGuard,
    timeout: httpx.Timeout,
    allow_private: bool,
    ok_detail: str,
) -> ProbeOutcome:
    try:
        async with open_public_stream(
            client,
            guard,
            request_url,
            method="POST",
            max_redirects=0,
            timeout=timeout,
            headers=headers,
            content=body,
            allow_query=False,
            allow_private=allow_private,
            allow_custom_port=allow_private,
        ) as (response, _validated):
            status_code = response.status_code
            payload = await _read_bounded_json(response)
    except (SourceFetchBlocked, SourceTooManyRedirects) as exc:
        raise ProviderCredentialInvalid(
            "Provider base URL is blocked by the outbound network safety policy."
        ) from exc
    except httpx.TimeoutException:
        return _outcome(provider_key, "timeout", _DETAIL_TIMEOUT)
    except httpx.RequestError:
        return _outcome(provider_key, "network_error", _DETAIL_NETWORK_ERROR)

    if status_code >= 400:
        category = _classify_http_status(status_code)
        return _outcome(provider_key, category, _detail_for_category(category))

    if payload is None:
        return _outcome(provider_key, "endpoint_error", _DETAIL_ENDPOINT_ERROR)
    envelope = payload.get("Response")
    if not isinstance(envelope, dict):
        return _outcome(provider_key, "endpoint_error", _DETAIL_ENDPOINT_ERROR)
    error = envelope.get("Error")
    if isinstance(error, dict):
        raw_code = error.get("Code")
        category = _classify_tc3_error_code(raw_code if isinstance(raw_code, str) else None)
        return _outcome(provider_key, category, _detail_for_category(category))
    error_code = envelope.get("ErrorCode")
    if (isinstance(error_code, int) and error_code != 0) or (
        isinstance(error_code, str) and error_code.strip() not in {"", "0"}
    ):
        return _outcome(provider_key, "endpoint_error", _DETAIL_ENDPOINT_ERROR)
    return _outcome(provider_key, "ok", ok_detail)
