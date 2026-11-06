class ProviderCredentialError(Exception):
    code = "PROVIDER_CREDENTIAL_ERROR"


class CredentialEncryptionUnavailable(ProviderCredentialError):
    code = "CREDENTIAL_ENCRYPTION_UNAVAILABLE"


class ProviderCredentialInvalid(ProviderCredentialError):
    code = "PROVIDER_CREDENTIAL_INVALID"


class ProviderCredentialNotFound(ProviderCredentialError):
    code = "PROVIDER_CREDENTIAL_NOT_FOUND"


class ProviderTestUnsupported(ProviderCredentialError):
    code = "PROVIDER_TEST_UNSUPPORTED"
