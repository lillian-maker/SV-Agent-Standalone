from cryptography.fernet import Fernet, InvalidToken

from app.domain.providers.errors import CredentialEncryptionUnavailable, ProviderCredentialInvalid


class FernetCredentialCipher:
    def __init__(self, key: str) -> None:
        if not key.strip():
            raise CredentialEncryptionUnavailable(
                "REM_CREDENTIAL_ENCRYPTION_KEY is not configured."
            )
        try:
            self._fernet = Fernet(key.encode("utf-8"))
        except ValueError as exc:
            raise CredentialEncryptionUnavailable(
                "REM_CREDENTIAL_ENCRYPTION_KEY is not a valid Fernet key."
            ) from exc

    def encrypt(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("utf-8")

    def decrypt(self, token: str) -> str:
        try:
            return self._fernet.decrypt(token.encode("utf-8")).decode("utf-8")
        except InvalidToken as exc:
            raise ProviderCredentialInvalid(
                "The stored provider credential cannot be decrypted with the configured key."
            ) from exc
