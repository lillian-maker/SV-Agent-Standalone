from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, Header, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.connectors.ssrf import SsrfGuard
from app.adapters.db.session import get_db_session
from app.adapters.providers.tencent_mps_tts import TencentMpsTtsProvider
from app.api.auth import constant_time_token_matches
from app.api.problems import ApiProblem
from app.api.routes.product_imports import get_ssrf_guard
from app.api.schemas.provider_settings import (
    ProviderDeleteOutput,
    ProviderSettingListOutput,
    ProviderSettingOutput,
    ProviderSettingUpdateInput,
    ProviderTestOutput,
    TtsVoiceListOutput,
    TtsVoiceOutput,
)
from app.application.provider_credential_factory import (
    build_provider_credential_service,
    credential_cipher,
)
from app.application.provider_credentials import ProviderSettingView
from app.domain.providers.credentials import ProviderKey
from app.domain.providers.errors import (
    CredentialEncryptionUnavailable,
    ProviderCredentialInvalid,
    ProviderTestUnsupported,
)
from app.ports.tts_provider import TtsProviderError
from app.settings import settings

router = APIRouter(tags=["settings"])


def _write_protected() -> bool:
    return True


async def require_settings_write_access(
    request: Request,
    x_settings_token: Annotated[str | None, Header(alias="X-Settings-Token")] = None,
) -> None:
    principal = getattr(request.state, "auth_principal", None)
    if principal is not None and principal.auth_source == "oidc_bearer":
        # OIDC Bearer requests are already gated by desktop.governance.write +
        # owner/billing_admin role in get_account_context.
        return
    if not constant_time_token_matches(
        x_settings_token,
        settings.settings_write_token,
        settings.settings_write_token_previous,
    ):
        raise ApiProblem(
            status=403,
            code="SETTINGS_WRITE_FORBIDDEN",
            title="Settings write forbidden",
            detail="The settings write token is missing or invalid.",
        )


def _output(view: ProviderSettingView) -> ProviderSettingOutput:
    return ProviderSettingOutput(
        provider_key=view.provider_key,
        label=view.label,
        role=view.role,
        kinds=[kind.value for kind in view.kinds],
        base_url=view.base_url,
        model=view.model,
        candidate_models=list(view.candidate_models),
        configured=view.configured,
        masked_key=view.masked_key,
        source=view.source,
        enabled=view.enabled,
        revision=view.revision,
        updated_at=view.updated_at,
    )


def _problem(exc: Exception) -> ApiProblem:
    if isinstance(exc, CredentialEncryptionUnavailable):
        return ApiProblem(
            status=503,
            code=exc.code,
            title="Credential encryption unavailable",
            detail=str(exc),
        )
    if isinstance(exc, ProviderTestUnsupported):
        return ApiProblem(
            status=422,
            code=exc.code,
            title="Provider test unsupported",
            detail=str(exc),
        )
    if isinstance(exc, ProviderCredentialInvalid):
        return ApiProblem(
            status=422,
            code=exc.code,
            title="Provider credential invalid",
            detail=str(exc),
        )
    return ApiProblem(
        status=500,
        code="PROVIDER_SETTINGS_ERROR",
        title="Provider settings error",
        detail="The provider settings request could not be completed.",
    )


@router.get(
    "/api/v1/settings/providers",
    response_model=ProviderSettingListOutput,
)
async def list_provider_settings(
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ProviderSettingListOutput:
    try:
        views = await build_provider_credential_service(session).list_settings()
    except (CredentialEncryptionUnavailable, ProviderCredentialInvalid) as exc:
        raise _problem(exc) from exc
    return ProviderSettingListOutput(
        providers=[_output(view) for view in views],
        encryption_configured=credential_cipher() is not None,
        write_protected=_write_protected(),
    )


@router.put(
    "/api/v1/settings/providers/{provider_key}",
    response_model=ProviderSettingOutput,
    dependencies=[Depends(require_settings_write_access)],
)
async def upsert_provider_setting(
    provider_key: ProviderKey,
    payload: ProviderSettingUpdateInput,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    guard: Annotated[SsrfGuard, Depends(get_ssrf_guard)],
) -> ProviderSettingOutput:
    service = build_provider_credential_service(session, ssrf_guard=guard)
    try:
        async with session.begin():
            view = await service.upsert(
                provider_key,
                base_url=payload.base_url,
                model=payload.model,
                api_key=payload.api_key,
                enabled=payload.enabled,
            )
    except (CredentialEncryptionUnavailable, ProviderCredentialInvalid) as exc:
        raise _problem(exc) from exc
    return _output(view)


@router.delete(
    "/api/v1/settings/providers/{provider_key}",
    response_model=ProviderDeleteOutput,
    dependencies=[Depends(require_settings_write_access)],
)
async def delete_provider_setting(
    provider_key: ProviderKey,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ProviderDeleteOutput:
    async with session.begin():
        deleted = await build_provider_credential_service(session).delete(provider_key)
    return ProviderDeleteOutput(provider_key=provider_key.value, deleted=deleted)


@router.post(
    "/api/v1/settings/providers/{provider_key}/test",
    response_model=ProviderTestOutput,
    dependencies=[Depends(require_settings_write_access)],
)
async def test_provider_setting(
    provider_key: ProviderKey,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    guard: Annotated[SsrfGuard, Depends(get_ssrf_guard)],
) -> ProviderTestOutput:
    service = build_provider_credential_service(session, ssrf_guard=guard)
    try:
        async with httpx.AsyncClient(
            timeout=settings.provider_test_timeout_seconds, trust_env=False
        ) as client:
            if provider_key is ProviderKey.TENCENT_MPS:
                credential = await service.resolve(provider_key)
                if credential is None:
                    raise ProviderCredentialInvalid(
                        "This provider has no stored or environment key."
                    )
                validated_base_url = await service.validate_base_url(credential.base_url)
                provider = TencentMpsTtsProvider(
                    client=client,
                    base_url=validated_base_url,
                    secret=credential.api_key,
                    timeout_seconds=settings.provider_test_timeout_seconds,
                    max_audio_bytes=settings.tts_max_audio_bytes,
                    guard=guard,
                )
                try:
                    voices = await provider.describe_voices(page_size=1)
                except TtsProviderError as exc:
                    return ProviderTestOutput(
                        provider_key=provider_key.value,
                        ok=False,
                        detail=str(exc),
                    )
                return ProviderTestOutput(
                    provider_key=provider_key.value,
                    ok=True,
                    detail=(
                        "Tencent Cloud MPS accepted the credential; "
                        f"{len(voices)} system voice(s) visible."
                    ),
                )
            result = await service.test(provider_key, client)
    except (
        CredentialEncryptionUnavailable,
        ProviderCredentialInvalid,
        ProviderTestUnsupported,
    ) as exc:
        raise _problem(exc) from exc
    return ProviderTestOutput(
        provider_key=result.provider_key,
        ok=result.ok,
        detail=result.detail,
    )


@router.get(
    "/api/v1/settings/providers/tencent_mps/voices",
    response_model=TtsVoiceListOutput,
)
async def list_tencent_mps_voices(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    guard: Annotated[SsrfGuard, Depends(get_ssrf_guard)],
) -> TtsVoiceListOutput:
    service = build_provider_credential_service(session, ssrf_guard=guard)
    try:
        credential = await service.resolve(ProviderKey.TENCENT_MPS)
        if credential is not None:
            await service.validate_base_url(credential.base_url)
    except (CredentialEncryptionUnavailable, ProviderCredentialInvalid) as exc:
        raise _problem(exc) from exc
    if credential is None:
        raise _problem(
            ProviderCredentialInvalid("Save a Tencent Cloud MPS credential before listing voices.")
        )
    async with httpx.AsyncClient(
        timeout=settings.provider_test_timeout_seconds,
        trust_env=False,
    ) as client:
        provider = TencentMpsTtsProvider(
            client=client,
            base_url=credential.base_url,
            secret=credential.api_key,
            timeout_seconds=settings.provider_test_timeout_seconds,
            max_audio_bytes=settings.tts_max_audio_bytes,
            guard=guard,
        )
        try:
            raw_voices = await provider.describe_voices(page_size=50)
        except TtsProviderError as exc:
            raise ApiProblem(
                status=502,
                code="TTS_VOICES_UNAVAILABLE",
                title="TTS voices unavailable",
                detail=str(exc),
            ) from exc
    return _voice_list(raw_voices, settings.tencent_mps_voice_id)


def _voice_list(
    raw_voices: list[dict[str, Any]],
    verified_voice_id: str,
) -> TtsVoiceListOutput:
    verified = verified_voice_id.strip()
    voices: list[TtsVoiceOutput] = []
    if verified:
        voices.append(
            TtsVoiceOutput(
                voice_id=verified,
                name="TTS-L1 default (verified)",
                category="default",
                compatible=True,
            )
        )
    for item in raw_voices:
        voice_id = item.get("VoiceId")
        if not isinstance(voice_id, str) or not voice_id or voice_id == verified:
            continue
        languages = item.get("Languages")
        voices.append(
            TtsVoiceOutput(
                voice_id=voice_id,
                name=(item["Name"] if isinstance(item.get("Name"), str) else "Unnamed voice"),
                category=(item["Category"] if isinstance(item.get("Category"), str) else None),
                gender=(item["Gender"] if isinstance(item.get("Gender"), str) else None),
                languages=[value for value in languages if isinstance(value, str)]
                if isinstance(languages, list)
                else [],
                compatible=None,
            )
        )
    return TtsVoiceListOutput(
        verified_voice_id=verified,
        warning=(
            "System voices may belong to other engines. Prefer the verified "
            "voice or smoke-test a voice before using it in a paid run."
        ),
        voices=voices,
    )
