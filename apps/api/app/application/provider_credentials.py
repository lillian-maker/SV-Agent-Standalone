from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from urllib.parse import urlparse
from uuid import UUID

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.connectors.ssrf import (
    SourceFetchBlocked,
    SsrfGuard,
)
from app.adapters.db.provider_credential_models import ProviderCredentialRecord
from app.adapters.db.provider_credential_repository import ProviderCredentialRepository
from app.application.provider_probe_store import (
    ProviderProbeStore,
    compute_credential_fingerprint,
    fingerprints_match,
)
from app.application.provider_probes import (
    ProbeCategory,
    ProbeOutcome,
    probe_provider,
    probe_spec,
)
from app.domain.providers.credentials import (
    PROVIDER_CATALOG,
    ProviderDefinition,
    ProviderKey,
    ProviderKind,
    ResolvedCredential,
    environment_key,
    mask_provider_secret,
    parse_tencent_mps_secret,
    parse_tencent_vod_aigc_secret,
    provider_definition,
)
from app.domain.providers.errors import (
    CredentialEncryptionUnavailable,
    ProviderCredentialInvalid,
)
from app.domain.providers.model_routes import ModelCandidate, ModelRoute
from app.ports.credential_cipher import CredentialCipher

VerificationStatus = Literal["unconfigured", "configured_unverified", "verified"]


@dataclass(frozen=True, slots=True)
class ProviderSettingView:
    provider_key: str
    label: str
    role: str
    kinds: tuple[ProviderKind, ...]
    base_url: str
    model: str
    candidate_models: tuple[str, ...]
    configured: bool
    masked_key: str | None
    source: Literal["database", "environment"] | None
    enabled: bool
    revision: int | None
    updated_at: datetime | None
    probe_supported: bool = True
    probe_proof_scope: str = ""
    manual_verification_hint: str | None = None
    verification_status: VerificationStatus = "unconfigured"
    verified_at: datetime | None = None
    last_probe_category: ProbeCategory | None = None
    last_probe_detail: str | None = None


@dataclass(frozen=True, slots=True)
class ProviderTestResult:
    provider_key: str
    ok: bool
    detail: str
    category: ProbeCategory = "ok"
    checked_at: datetime | None = None
    proof_scope: str = ""


class ProviderCredentialService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        cipher: CredentialCipher | None,
        environment: Mapping[str, str],
        script_provider_key: str = "openai",
        ssrf_guard: SsrfGuard | None = None,
        allow_private_base_urls: bool = False,
        probe_timeout_seconds: float = 10.0,
        probe_store: ProviderProbeStore | None = None,
        platform_service: object | None = None,
    ) -> None:
        self._repository = ProviderCredentialRepository(session)
        self._cipher = cipher
        self._environment = environment
        self._script_provider_key = script_provider_key
        self._ssrf_guard = ssrf_guard or SsrfGuard()
        self._allow_private_base_urls = allow_private_base_urls
        self._probe_timeout_seconds = probe_timeout_seconds
        self._probe_store = probe_store
        self._platform_service = platform_service

    @property
    def tenant_id(self) -> UUID:
        return self._repository.tenant_id

    async def list_settings(self) -> list[ProviderSettingView]:
        records = {record.provider_key: record for record in await self._repository.list()}
        views: list[ProviderSettingView] = []
        for definition in PROVIDER_CATALOG:
            record = records.get(definition.key.value)
            view = self._view(definition, record)
            view = await self._enrich_probe_status(definition, record, view)
            views.append(view)
        return views

    async def upsert(
        self,
        provider_key: ProviderKey,
        *,
        base_url: str,
        model: str,
        api_key: str | None,
        enabled: bool,
    ) -> ProviderSettingView:
        definition = provider_definition(provider_key)
        normalized_base_url = await self.validate_base_url(base_url)
        normalized_model = _validate_model(model)
        # Fail closed on ALL writes when encryption key is missing (including metadata-only updates).
        if self._cipher is None:
            raise CredentialEncryptionUnavailable(
                "Set REM_CREDENTIAL_ENCRYPTION_KEY before storing provider keys."
            )
        existing = await self._repository.get(provider_key.value)
        secret = api_key.strip() if api_key is not None else ""
        if secret:
            key_last4 = _secret_last4(definition.key, secret)
            encrypted = self._cipher.encrypt(secret)
        elif existing is not None:
            encrypted = existing.encrypted_api_key
            key_last4 = existing.key_last4
        else:
            raise ProviderCredentialInvalid("An API key is required for a new provider.")
        record = await self._repository.upsert(
            provider_key=definition.key.value,
            base_url=normalized_base_url,
            model=normalized_model,
            encrypted_api_key=encrypted,
            key_last4=key_last4,
            enabled=enabled,
        )
        view = self._view(definition, record)
        return await self._enrich_probe_status(definition, record, view)

    async def delete(self, provider_key: ProviderKey) -> bool:
        return await self._repository.delete(provider_key.value)

    async def resolve_with_metadata(
        self,
        provider_key: ProviderKey,
        *,
        allow_managed_fallback: bool = False,
        raise_if_managed_disabled: bool = False,
    ) -> tuple[ResolvedCredential, int | None] | None:
        definition = provider_definition(provider_key)
        record = await self._repository.get(provider_key.value)
        if record is not None and record.enabled:
            if self._cipher is None:
                raise CredentialEncryptionUnavailable(
                    "Set REM_CREDENTIAL_ENCRYPTION_KEY to read stored provider keys."
                )
            return (
                ResolvedCredential(
                    provider_key=definition.key,
                    base_url=record.base_url,
                    model=record.model,
                    api_key=self._cipher.decrypt(record.encrypted_api_key),
                    source="database",
                ),
                record.revision,
            )
        # B4 / AD-6: tenant has no enabled BYOK credential -> try platform-managed fallback.
        if allow_managed_fallback and self._platform_service is not None:
            from app.application.platform_credentials import PlatformCredentialService

            assert isinstance(self._platform_service, PlatformCredentialService)
            managed = await self._platform_service.resolve(
                provider_key,
                raise_if_disabled=raise_if_managed_disabled,
            )
            if managed is not None:
                return managed, None
        env_cred = self._environment_credential(definition)
        if env_cred is None:
            return None
        return env_cred, None

    async def resolve(
        self,
        provider_key: ProviderKey,
        *,
        allow_managed_fallback: bool = False,
        raise_if_managed_disabled: bool = False,
    ) -> ResolvedCredential | None:
        resolved = await self.resolve_with_metadata(
            provider_key,
            allow_managed_fallback=allow_managed_fallback,
            raise_if_managed_disabled=raise_if_managed_disabled,
        )
        return None if resolved is None else resolved[0]

    async def current_script_credential(
        self, *, allow_managed_fallback: bool = False
    ) -> ResolvedCredential | None:
        try:
            provider_key = ProviderKey(self._script_provider_key)
        except ValueError:
            return None
        return await self.resolve(provider_key, allow_managed_fallback=allow_managed_fallback)

    async def resolve_route(
        self,
        route: ModelRoute,
        *,
        allow_managed_fallback: bool = False,
        raise_if_managed_disabled: bool = False,
    ) -> list[tuple[ModelCandidate, ResolvedCredential]]:
        resolved: list[tuple[ModelCandidate, ResolvedCredential]] = []
        for candidate in route.candidates:
            credential = await self.resolve(
                candidate.provider_key,
                allow_managed_fallback=allow_managed_fallback,
                raise_if_managed_disabled=raise_if_managed_disabled,
            )
            if credential is not None:
                resolved.append((candidate, credential))
        return resolved

    async def validate_base_url(self, value: str) -> str:
        candidate = _validate_base_url(value)
        try:
            await self._ssrf_guard.validate(
                candidate,
                allow_query=False,
                allow_private=self._allow_private_base_urls,
                allow_custom_port=self._allow_private_base_urls,
            )
        except SourceFetchBlocked as exc:
            raise ProviderCredentialInvalid(
                "Provider base URL is blocked by the outbound network safety policy."
            ) from exc
        return candidate

    def fingerprint_for_credential(
        self,
        credential: ResolvedCredential,
        *,
        revision: int | None,
    ) -> str:
        return compute_credential_fingerprint(
            provider_key=credential.provider_key,
            source=credential.source,
            revision=revision,
            base_url=credential.base_url,
            model=credential.model,
            api_key=credential.api_key,
        )

    async def test(
        self,
        provider_key: ProviderKey,
        client: httpx.AsyncClient,
        *,
        resolved: tuple[ResolvedCredential, int | None] | None = None,
    ) -> ProviderTestResult:
        if resolved is None:
            resolved = await self.resolve_with_metadata(provider_key)
        if resolved is None:
            raise ProviderCredentialInvalid("This provider has no stored or environment key.")
        credential, _revision = resolved
        validated_base_url = await self.validate_base_url(credential.base_url)
        outcome: ProbeOutcome = await probe_provider(
            provider_key,
            base_url=validated_base_url,
            api_key=credential.api_key,
            client=client,
            guard=self._ssrf_guard,
            timeout_seconds=self._probe_timeout_seconds,
            allow_private_base_urls=self._allow_private_base_urls,
        )
        return ProviderTestResult(
            provider_key=outcome.provider_key,
            ok=outcome.ok,
            detail=outcome.detail,
            category=outcome.category,
            checked_at=outcome.checked_at,
            proof_scope=outcome.proof_scope,
        )

    async def _enrich_probe_status(
        self,
        definition: ProviderDefinition,
        record: ProviderCredentialRecord | None,
        view: ProviderSettingView,
    ) -> ProviderSettingView:
        spec = probe_spec(definition.key)
        verification_status: VerificationStatus = (
            "configured_unverified" if (view.configured and view.enabled) else "unconfigured"
        )
        verified_at: datetime | None = None
        last_probe_category: ProbeCategory | None = None
        last_probe_detail: str | None = None

        if (
            self._probe_store is not None
            and view.configured
            and view.enabled
        ):
            stored = await self._probe_store.get_verification(self.tenant_id, definition.key)
            if stored is not None:
                current_fingerprint = self._current_fingerprint_safe(definition, record)
                if current_fingerprint is not None and fingerprints_match(
                    stored.fingerprint, current_fingerprint
                ):
                    last_probe_category = stored.category  # type: ignore[assignment]
                    last_probe_detail = stored.detail
                    if stored.ok:
                        verification_status = "verified"
                        verified_at = stored.checked_at

        return ProviderSettingView(
            provider_key=view.provider_key,
            label=view.label,
            role=view.role,
            kinds=view.kinds,
            base_url=view.base_url,
            model=view.model,
            candidate_models=view.candidate_models,
            configured=view.configured,
            masked_key=view.masked_key,
            source=view.source,
            enabled=view.enabled,
            revision=view.revision,
            updated_at=view.updated_at,
            probe_supported=spec.supported,
            probe_proof_scope=spec.proof_scope,
            manual_verification_hint=spec.manual_verification_hint,
            verification_status=verification_status,
            verified_at=verified_at,
            last_probe_category=last_probe_category,
            last_probe_detail=last_probe_detail,
        )

    def _current_fingerprint_safe(
        self,
        definition: ProviderDefinition,
        record: ProviderCredentialRecord | None,
    ) -> str | None:
        if record is not None and record.enabled:
            if self._cipher is None:
                return None
            try:
                api_key = self._cipher.decrypt(record.encrypted_api_key)
            except (CredentialEncryptionUnavailable, ProviderCredentialInvalid):
                return None
            return compute_credential_fingerprint(
                provider_key=definition.key,
                source="database",
                revision=record.revision,
                base_url=record.base_url,
                model=record.model,
                api_key=api_key,
            )
        env_cred = self._environment_credential(definition)
        if env_cred is None:
            return None
        return compute_credential_fingerprint(
            provider_key=definition.key,
            source="environment",
            revision=None,
            base_url=env_cred.base_url,
            model=env_cred.model,
            api_key=env_cred.api_key,
        )

    def _view(
        self, definition: ProviderDefinition, record: ProviderCredentialRecord | None
    ) -> ProviderSettingView:
        if record is not None:
            return ProviderSettingView(
                provider_key=definition.key.value,
                label=definition.label,
                role=definition.role,
                kinds=definition.kinds,
                base_url=record.base_url,
                model=record.model,
                candidate_models=definition.candidate_models,
                configured=True,
                masked_key=f"****{record.key_last4}",
                source="database",
                enabled=record.enabled,
                revision=record.revision,
                updated_at=record.updated_at,
            )
        environment = self._environment_credential(definition)
        if environment is None:
            return ProviderSettingView(
                provider_key=definition.key.value,
                label=definition.label,
                role=definition.role,
                kinds=definition.kinds,
                base_url=definition.default_base_url,
                model=definition.default_model,
                candidate_models=definition.candidate_models,
                configured=False,
                masked_key=None,
                source=None,
                enabled=False,
                revision=None,
                updated_at=None,
            )
        return ProviderSettingView(
            provider_key=definition.key.value,
            label=definition.label,
            role=definition.role,
            kinds=definition.kinds,
            base_url=environment.base_url,
            model=environment.model,
            candidate_models=definition.candidate_models,
            configured=True,
            masked_key=mask_provider_secret(definition.key, environment.api_key),
            source="environment",
            enabled=True,
            revision=None,
            updated_at=None,
        )

    def _environment_credential(self, definition: ProviderDefinition) -> ResolvedCredential | None:
        key = self._environment.get(environment_key(definition), "")
        if not key.strip() and definition.key is ProviderKey.OPENAI:
            key = self._environment.get("REM_PROVIDER_API_KEY", "")
        if not key.strip():
            return None
        return ResolvedCredential(
            provider_key=definition.key,
            base_url=self._environment_base_url(definition),
            model=self._environment_model(definition),
            api_key=key.strip(),
            source="environment",
        )

    def _environment_base_url(self, definition: ProviderDefinition) -> str:
        if definition.key is ProviderKey.OPENAI:
            configured = self._environment.get("REM_PROVIDER_BASE_URL", "")
            if configured.strip():
                return configured.strip()
        prefix = definition.key.value.upper()
        for suffix in ("_BASE_URL", "_BASE"):
            configured = self._environment.get(f"REM_{prefix}{suffix}", "")
            if configured.strip():
                return configured.strip()
        return definition.default_base_url

    def _environment_model(self, definition: ProviderDefinition) -> str:
        if definition.key is ProviderKey.OPENAI:
            configured = self._environment.get("REM_PROVIDER_MODEL", "")
            if configured.strip():
                return configured.strip()
        if definition.key is ProviderKey.TOKENHUB:
            configured = self._environment.get("REM_TOKENHUB_TEXT_MODEL", "")
            if configured.strip():
                return configured.strip()
        configured = self._environment.get(f"REM_{definition.key.value.upper()}_MODEL", "")
        return configured.strip() or definition.default_model


def _secret_last4(provider_key: ProviderKey, secret: str) -> str:
    if provider_key is ProviderKey.TENCENT_MPS:
        secret_id, _secret_key = parse_tencent_mps_secret(secret)
        return secret_id[-4:]
    if provider_key is ProviderKey.TENCENT_VOD_AIGC:
        _sub_app_id, secret_id, _secret_key = parse_tencent_vod_aigc_secret(secret)
        return secret_id[-4:]
    return secret[-4:]


def _validate_base_url(value: str) -> str:
    candidate = value.strip()
    parsed = urlparse(candidate)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.netloc
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ProviderCredentialInvalid(
            "Base URL must be a plain HTTP or HTTPS URL without credentials, query or fragment."
        )
    return candidate.rstrip("/")


def _validate_model(value: str) -> str:
    candidate = value.strip()
    if not candidate or len(candidate) > 200:
        raise ProviderCredentialInvalid("Model must be between 1 and 200 characters.")
    return candidate
