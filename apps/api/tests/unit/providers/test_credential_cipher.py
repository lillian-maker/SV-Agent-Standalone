import pytest
from cryptography.fernet import Fernet

from app.adapters.crypto.fernet_cipher import FernetCredentialCipher
from app.domain.providers.credentials import (
    PROVIDER_CATALOG,
    ProviderKey,
    mask_secret,
    parse_tencent_mps_secret,
    parse_tencent_vod_aigc_secret,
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
    assert provider_definition(ProviderKey.TENCENT_MPS).default_model == "tts-l1-v3"
    assert provider_definition(ProviderKey.TENCENT_VOD_AIGC).default_model == "OG:image2_high"
    assert mask_secret("sk-secret-abcd") == "****abcd"
    assert mask_secret("ab") == "****ab"


@pytest.mark.parametrize(
    "secret",
    [
        "AKIDsecret-id:secret-key",
        "AKIDsecret-id\nsecret-key",
        '{"secret_id":"AKIDsecret-id","secret_key":"secret-key"}',
        '{"SecretId":"AKIDsecret-id","SecretKey":"secret-key"}',
    ],
)
def test_tencent_mps_secret_accepts_the_supported_formats(secret: str) -> None:
    assert parse_tencent_mps_secret(secret) == ("AKIDsecret-id", "secret-key")


@pytest.mark.parametrize(
    "secret",
    [
        "",
        "only-one-value",
        "AKIDsecret-id:",
        '{"secret_id":"AKIDsecret-id"}',
        "not-json",
    ],
)
def test_tencent_mps_secret_rejects_incomplete_values(secret: str) -> None:
    with pytest.raises(ProviderCredentialInvalid):
        parse_tencent_mps_secret(secret)


@pytest.mark.parametrize(
    "secret",
    [
        "1234567890:AKIDsecret-id:secret-key",
        "1234567890\nAKIDsecret-id\nsecret-key",
        "subappid:1234567890\nSecretId:AKIDsecret-id\nSecretKey:secret-key",
        '{"sub_app_id":1234567890,"secret_id":"AKIDsecret-id","secret_key":"secret-key"}',
        '{"SubAppId":1234567890,"SecretId":"AKIDsecret-id","SecretKey":"secret-key"}',
    ],
)
def test_tencent_vod_aigc_secret_accepts_the_supported_formats(
    secret: str,
) -> None:
    assert parse_tencent_vod_aigc_secret(secret) == (
        1234567890,
        "AKIDsecret-id",
        "secret-key",
    )


@pytest.mark.parametrize(
    "secret",
    [
        "",
        "not-a-secret",
        "not-a-number:AKIDsecret-id:secret-key",
        "1234567890:AKIDsecret-id",
        "1234567890::secret-key",
        '{"sub_app_id":1234567890,"secret_id":"AKIDsecret-id"}',
    ],
)
def test_tencent_vod_aigc_secret_rejects_incomplete_values(secret: str) -> None:
    with pytest.raises(ProviderCredentialInvalid):
        parse_tencent_vod_aigc_secret(secret)
