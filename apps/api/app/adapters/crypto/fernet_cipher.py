from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from app.domain.providers.errors import CredentialEncryptionUnavailable, ProviderCredentialInvalid


class FernetCredentialCipher:
    def __init__(self, key: str, *, previous_key: str | None = None) -> None:
        primary = key.strip()
        if not primary:
            raise CredentialEncryptionUnavailable(
                "REM_CREDENTIAL_ENCRYPTION_KEY is not configured."
            )
        keys: list[Fernet] = []
        try:
            keys.append(Fernet(primary.encode("utf-8")))
        except ValueError as exc:
            raise CredentialEncryptionUnavailable(
                "REM_CREDENTIAL_ENCRYPTION_KEY is not a valid Fernet key."
            ) from exc
        if previous_key and previous_key.strip():
            try:
                keys.append(Fernet(previous_key.strip().encode("utf-8")))
            except ValueError as exc:
                raise CredentialEncryptionUnavailable(
                    "REM_CREDENTIAL_ENCRYPTION_KEY_PREVIOUS is not a valid Fernet key."
                ) from exc
        self._fernet = MultiFernet(keys) if len(keys) > 1 else keys[0]

    def encrypt(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("utf-8")

    def decrypt(self, token: str) -> str:
        try:
            return self._fernet.decrypt(token.encode("utf-8")).decode("utf-8")
        except InvalidToken as exc:
            raise ProviderCredentialInvalid(
                "The stored provider credential cannot be decrypted with the configured key."
            ) from exc
