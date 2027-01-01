import logging
from datetime import UTC, datetime
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, Header, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.connectors.ssrf import SsrfGuard
from app.adapters.db.session import get_db_session
from app.adapters.providers.tencent_mps_tts import TencentMpsTtsProvider
from app.api.account_context import evaluate_settings_write_access
from app.api.auth import constant_time_token_matches
from app.api.problems import ApiProblem
from app.api.routes.product_imports import get_ssrf_guard
from app.api.schemas.provider_settings import (
    ProviderDeleteOutput,
    ProviderSettingListOutput,
    ProviderSettingOutput,
    ProviderSettingUpdateInput,
    ProviderTestOutput,
    SetupWizardOutput,
    SetupWizardRequirementOutput,
    SetupWizardSceneReadinessOutput,
    TtsVoiceListOutput,
    TtsVoiceOutput,
)
from app.application.paid_calls_guard import is_paid_calls_enabled
from app.application.provider_credential_factory import (
    build_provider_credential_service,
    credential_cipher,
)
from app.application.provider_credentials import ProviderSettingView
from app.application.provider_probe_store import (
    DEFAULT_PROBE_COOLDOWN_SECONDS,
    ProbeVerificationRecord,
    ProviderProbeStore,
    RedisProviderProbeStore,
)
from app.domain.providers.credentials import ProviderKey
from app.domain.providers.errors import (
    CredentialEncryptionUnavailable,
    ProviderCredentialInvalid,
    ProviderTestUnsupported,
)
from app.domain.sage_contracts.error_codes import seller_user_message
from app.domain.video.scenes import SCENE_CATALOG, SceneKey
from app.observability.logging import redact_text
from app.ports.tts_provider import TtsProviderError
from app.settings import settings

router = APIRouter(tags=["settings"])

_DEFAULT_PROBE_STORE = RedisProviderProbeStore()

# Grounded directly in worker/tasks.py:904-906,930 & domain/video/scenes.py:
# - text.generate routes vod -> tokenhub; video strictly requires tokenhub.
# - keyframe/thumbnail images use tencent_vod_aigc (S1, S2, S5).
# - voiceover TTS uses tencent_mps (S1-S5).
_SCENE_REQUIRED_PROVIDERS: dict[SceneKey, tuple[str, ...]] = {
    SceneKey.FAST_MODE: ("tokenhub",),
    SceneKey.S1_PRODUCT_DIRECT: ("tokenhub", "tencent_vod_aigc", "tencent_mps"),
    SceneKey.S2_BRAND_CAMPAIGN: ("tokenhub", "tencent_vod_aigc", "tencent_mps"),
    SceneKey.S3_INFLUENCER_REMIX: ("tokenhub", "tencent_mps"),
    SceneKey.S4_LIVE_SHOOT: ("tokenhub", "tencent_mps"),
    SceneKey.S5_BRAND_VLOG: ("tokenhub", "tencent_vod_aigc", "tencent_mps"),
}


def get_probe_store() -> ProviderProbeStore:
    return _DEFAULT_PROBE_STORE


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
        probe_supported=view.probe_supported,
        probe_proof_scope=view.probe_proof_scope,
        manual_verification_hint=view.manual_verification_hint,
        verification_status=view.verification_status,
        verified_at=view.verified_at,
        last_probe_category=view.last_probe_category,
        last_probe_detail=view.last_probe_detail,
    )


def _build_setup_wizard(views: list[ProviderSettingView]) -> SetupWizardOutput:
    by_key = {view.provider_key: view for view in views}

    def _status(key: str) -> str:
        item = by_key.get(key)
        return item.verification_status if item is not None else "unconfigured"

    requirements = [
        SetupWizardRequirementOutput(
            key="text_and_video",
            title="文本与视频主通道（TokenHub）",
            provider_key="tokenhub",
            required_for=["FAST", "S1", "S2", "S3", "S4", "S5"],
            optional_backup_provider_keys=["vod"],
            status=by_key["tokenhub"].verification_status,
            description=(
                "当前运行路由中文本候选为 vod → tokenhub，视频生成固定使用 TokenHub；"
                "配置并验证 TokenHub 即可解锁快速模式（FAST）。"
            ),
        ),
        SetupWizardRequirementOutput(
            key="image",
            title="关键帧与封面生图（腾讯云 VOD AIGC）",
            provider_key="tencent_vod_aigc",
            required_for=["S1", "S2", "S5"],
            status=by_key["tencent_vod_aigc"].verification_status,
            description="用于 S1/S2/S5 关键帧与封面图生成，填写 SubAppId:SecretId:SecretKey。",
        ),
        SetupWizardRequirementOutput(
            key="voice",
            title="视频旁白配音（腾讯云 MPS TTS）",
            provider_key="tencent_mps",
            required_for=["S1", "S2", "S3", "S4", "S5"],
            status=by_key["tencent_mps"].verification_status,
            description="用于 S1–S5 旁白语音合成，填写 SecretId:SecretKey。",
        ),
    ]

    scenes: list[SetupWizardSceneReadinessOutput] = []
    for scene in SCENE_CATALOG:
        required = list(_SCENE_REQUIRED_PROVIDERS[scene.key])
        missing = [key for key in required if _status(key) == "unconfigured"]
        unverified = [key for key in required if _status(key) == "configured_unverified"]
        scenes.append(
            SetupWizardSceneReadinessOutput(
                scene_code=scene.code,
                scene_key=scene.key.value,
                label=scene.label,
                required_providers=required,
                missing_providers=missing,
                unverified_providers=unverified,
                ready=not missing and not unverified,
            )
        )

    fast_ready = _status("tokenhub") == "verified"
    all_ready = all(
        _status(key) == "verified"
        for key in ("tokenhub", "tencent_vod_aigc", "tencent_mps")
    )
    return SetupWizardOutput(
        requirements=requirements,
        scenes=scenes,
        fast_mode_ready=fast_ready,
        all_scenes_ready=all_ready,
        ready_for_first_project=fast_ready,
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
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    probe_store: Annotated[ProviderProbeStore, Depends(get_probe_store)],
) -> ProviderSettingListOutput:
    try:
        views = await build_provider_credential_service(
            session, probe_store=probe_store
        ).list_settings()
    except (CredentialEncryptionUnavailable, ProviderCredentialInvalid) as exc:
        raise _problem(exc) from exc
    principal = getattr(request.state, "auth_principal", None)
    account_context = getattr(request.state, "account_context", None)
    write_access_mode, can_write_settings = evaluate_settings_write_access(
        principal, account_context, cfg=settings
    )
    paid_calls_enabled, paid_calls_source = await is_paid_calls_enabled()
    return ProviderSettingListOutput(
        providers=[_output(view) for view in views],
        encryption_configured=credential_cipher() is not None,
        write_protected=_write_protected(),
        write_access_mode=write_access_mode,
        can_write_settings=can_write_settings,
        paid_calls_enabled=paid_calls_enabled,
        paid_calls_source=paid_calls_source,
        live_charge_enabled=settings.store_workflow_live_charge_enabled,
        setup_wizard=_build_setup_wizard(views),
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
    probe_store: Annotated[ProviderProbeStore, Depends(get_probe_store)],
) -> ProviderSettingOutput:
    service = build_provider_credential_service(
        session, ssrf_guard=guard, probe_store=probe_store
    )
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
    await probe_store.clear_verification(service.tenant_id, provider_key)
    refreshed = await service.list_settings()
    current = next(
        (item for item in refreshed if item.provider_key == provider_key.value),
        view,
    )
    return _output(current)


@router.delete(
    "/api/v1/settings/providers/{provider_key}",
    response_model=ProviderDeleteOutput,
    dependencies=[Depends(require_settings_write_access)],
)
async def delete_provider_setting(
    provider_key: ProviderKey,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    probe_store: Annotated[ProviderProbeStore, Depends(get_probe_store)],
) -> ProviderDeleteOutput:
    service = build_provider_credential_service(session, probe_store=probe_store)
    async with session.begin():
        deleted = await service.delete(provider_key)
    await probe_store.clear_verification(service.tenant_id, provider_key)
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
    probe_store: Annotated[ProviderProbeStore, Depends(get_probe_store)],
) -> ProviderTestOutput:
    service = build_provider_credential_service(
        session, ssrf_guard=guard, probe_store=probe_store
    )
    try:
        resolved = await service.resolve_with_metadata(provider_key)
        if resolved is None:
            raise ProviderCredentialInvalid("This provider has no stored or environment key.")
        credential, revision = resolved
        await service.validate_base_url(credential.base_url)

        acquired, retry_after = await probe_store.acquire_cooldown(
            service.tenant_id,
            provider_key,
            cooldown_seconds=DEFAULT_PROBE_COOLDOWN_SECONDS,
        )
        if not acquired:
            raise ApiProblem(
                status=429,
                code="PROVIDER_RATE_LIMITED",
                title="Provider test rate limited",
                detail=f"探活请求过于频繁，请在 {retry_after} 秒后再试。",
                headers={"Retry-After": str(retry_after)},
            )

        async with httpx.AsyncClient(
            timeout=settings.provider_test_timeout_seconds, trust_env=False
        ) as client:
            result = await service.test(provider_key, client, resolved=resolved)
    except (
        CredentialEncryptionUnavailable,
        ProviderCredentialInvalid,
        ProviderTestUnsupported,
    ) as exc:
        raise _problem(exc) from exc

    checked_at = result.checked_at or datetime.now(UTC)
    fingerprint = service.fingerprint_for_credential(credential, revision=revision)
    await probe_store.set_verification(
        service.tenant_id,
        provider_key,
        ProbeVerificationRecord(
            fingerprint=fingerprint,
            ok=result.ok,
            category=result.category,
            detail=result.detail,
            checked_at=checked_at,
        ),
    )
    return ProviderTestOutput(
        provider_key=result.provider_key,
        ok=result.ok,
        detail=result.detail,
        category=result.category,
        checked_at=checked_at,
        proof_scope=result.proof_scope,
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
            logging.getLogger(__name__).warning(
                "TTS voice listing failed",
                extra={
                    "event": "tts_voices_unavailable",
                    "error_code": "TTS_VOICES_UNAVAILABLE",
                    "raw_error": redact_text(str(exc))[:1000],
                },
            )
            raise ApiProblem(
                status=502,
                code="TTS_VOICES_UNAVAILABLE",
                title="TTS voices unavailable",
                detail=seller_user_message("TTS_VOICES_UNAVAILABLE"),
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
