import os

from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.connectors.ssrf import SsrfGuard
from app.adapters.crypto.fernet_cipher import FernetCredentialCipher
from app.application.provider_credentials import ProviderCredentialService
from app.application.provider_probe_store import ProviderProbeStore
from app.ports.credential_cipher import CredentialCipher
from app.settings import settings


def credential_cipher() -> CredentialCipher | None:
    configured = settings.credential_encryption_key
    if configured is None or not configured.get_secret_value().strip():
        return None
    return FernetCredentialCipher(configured.get_secret_value())


def build_provider_credential_service(
    session: AsyncSession,
    *,
    ssrf_guard: SsrfGuard | None = None,
    probe_store: ProviderProbeStore | None = None,
) -> ProviderCredentialService:
    return ProviderCredentialService(
        session,
        cipher=credential_cipher(),
        environment=os.environ,
        script_provider_key=settings.script_provider_key,
        ssrf_guard=ssrf_guard,
        allow_private_base_urls=settings.private_provider_base_urls_allowed,
        probe_timeout_seconds=settings.provider_test_timeout_seconds,
        probe_store=probe_store,
    )
