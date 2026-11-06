import pytest
from cryptography.fernet import Fernet

from app.adapters.crypto.fernet_cipher import FernetCredentialCipher
from app.domain.providers.credentials import (
    PROVIDER_CATALOG,
    ProviderKey,
    mask_secret,
    provider_definition,
)
from app.domain.providers.errors import (
    CredentialEncryptionUnavailable,
    ProviderCredentialInvalid,
)


def test_fernet_cipher_round_trips_without_storing_plaintext() -> None:
    cipher = FernetCredentialCipher(Fernet.generate_key().decode())

    token = cipher.encrypt("sk-secret-value")

    assert "sk-secret-value" not in token
    assert cipher.decrypt(token) == "sk-secret-value"


def test_fernet_cipher_rejects_missing_or_invalid_keys() -> None:
    with pytest.raises(CredentialEncryptionUnavailable):
        FernetCredentialCipher("")
    with pytest.raises(CredentialEncryptionUnavailable):
        FernetCredentialCipher("not-a-fernet-key")


def test_fernet_cipher_rejects_a_foreign_token() -> None:
    first = FernetCredentialCipher(Fernet.generate_key().decode())
    second = FernetCredentialCipher(Fernet.generate_key().decode())

    with pytest.raises(ProviderCredentialInvalid):
        second.decrypt(first.encrypt("sk-secret-value"))


def test_catalog_covers_the_shared_provider_matrix() -> None:
    assert {definition.key for definition in PROVIDER_CATALOG} == set(ProviderKey)
    assert provider_definition(ProviderKey.SEEDANCE).default_model == "seedance-2.0"
    assert mask_secret("sk-secret-abcd") == "****abcd"
    assert mask_secret("ab") == "****ab"
