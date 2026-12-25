from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from urllib.parse import urlparse

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.connectors.ssrf import (
    SourceFetchBlocked,
    SourceTooManyRedirects,
    SsrfGuard,
    open_public_stream,
)
from app.adapters.db.provider_credential_models import ProviderCredentialRecord
from app.adapters.db.provider_credential_repository import ProviderCredentialRepository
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
    ProviderTestUnsupported,
)
from app.domain.providers.model_routes import ModelCandidate, ModelRoute
from app.ports.credential_cipher import CredentialCipher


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


@dataclass(frozen=True, slots=True)
class ProviderTestResult:
    provider_key: str
    ok: bool
    detail: str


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
    ) -> None:
        self._repository = ProviderCredentialRepository(session)
        self._cipher = cipher
        self._environment = environment
        self._script_provider_key = script_provider_key
        self._ssrf_guard = ssrf_guard or SsrfGuard()
        self._allow_private_base_urls = allow_private_base_urls

    async def list_settings(self) -> list[ProviderSettingView]:
        records = {record.provider_key: record for record in await self._repository.list()}
        return [
            self._view(definition, records.get(definition.key.value))
            for definition in PROVIDER_CATALOG
        ]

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
        existing = await self._repository.get(provider_key.value)
        secret = api_key.strip() if api_key is not None else ""
        if secret:
            if self._cipher is None:
                raise CredentialEncryptionUnavailable(
                    "Set REM_CREDENTIAL_ENCRYPTION_KEY before storing provider keys."
                )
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
        return self._view(definition, record)

    async def delete(self, provider_key: ProviderKey) -> bool:
        return await self._repository.delete(provider_key.value)

    async def resolve(self, provider_key: ProviderKey) -> ResolvedCredential | None:
        definition = provider_definition(provider_key)
        record = await self._repository.get(provider_key.value)
        if record is not None and record.enabled:
            if self._cipher is None:
                raise CredentialEncryptionUnavailable(
                    "Set REM_CREDENTIAL_ENCRYPTION_KEY to read stored provider keys."
                )
            return ResolvedCredential(
                provider_key=definition.key,
                base_url=record.base_url,
                model=record.model,
                api_key=self._cipher.decrypt(record.encrypted_api_key),
                source="database",
            )
        return self._environment_credential(definition)

    async def current_script_credential(self) -> ResolvedCredential | None:
        try:
            provider_key = ProviderKey(self._script_provider_key)
        except ValueError:
            return None
        return await self.resolve(provider_key)

    async def resolve_route(
        self, route: ModelRoute
    ) -> list[tuple[ModelCandidate, ResolvedCredential]]:
        resolved: list[tuple[ModelCandidate, ResolvedCredential]] = []
        for candidate in route.candidates:
            credential = await self.resolve(candidate.provider_key)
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

    async def test(
        self, provider_key: ProviderKey, client: httpx.AsyncClient
    ) -> ProviderTestResult:
        definition = provider_definition(provider_key)
        credential = await self.resolve(provider_key)
        if credential is None:
            raise ProviderCredentialInvalid("This provider has no stored or environment key.")
        if ProviderKind.TEXT not in definition.kinds:
            raise ProviderTestUnsupported(
                "Connection testing is only implemented for text providers."
            )
        validated_base_url = await self.validate_base_url(credential.base_url)
        headers: dict[str, str] = {}
        if definition.key is ProviderKey.ANTHROPIC:
            headers = {
                "x-api-key": credential.api_key,
                "anthropic-version": "2023-06-01",
            }
            url = f"{validated_base_url}/v1/models"
        else:
            headers = {"Authorization": f"Bearer {credential.api_key}"}
            url = f"{validated_base_url}/models"
        timeout = httpx.Timeout(10, connect=5)
        try:
            async with open_public_stream(
                client,
                self._ssrf_guard,
                url,
                max_redirects=0,
                timeout=timeout,
                headers=headers,
                allow_query=False,
                allow_private=self._allow_private_base_urls,
                allow_custom_port=self._allow_private_base_urls,
            ) as (response, _validated):
                status_code = response.status_code
        except (SourceFetchBlocked, SourceTooManyRedirects) as exc:
            raise ProviderCredentialInvalid(
                "Provider base URL is blocked by the outbound network safety policy."
            ) from exc
        except httpx.RequestError:
            return ProviderTestResult(
                provider_key=definition.key.value,
                ok=False,
                detail="The provider endpoint could not be reached.",
            )
        if status_code >= 400:
            return ProviderTestResult(
                provider_key=definition.key.value,
                ok=False,
                detail=f"The provider rejected the request with status {status_code}.",
            )
        return ProviderTestResult(
            provider_key=definition.key.value,
            ok=True,
            detail="The provider accepted the credential.",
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
