from __future__ import annotations


class TenantContextError(Exception):
    """Base error for tenant/account context failures."""

    status: int = 500
    code: str = "TENANT_CONTEXT_ERROR"
    title: str = "Tenant context error"


class AccountContextRequiredError(TenantContextError):
    status = 400
    code = "ACCOUNT_CONTEXT_REQUIRED"
    title = "Account context required"


class AccountUnavailableError(TenantContextError):
    status = 403
    code = "ACCOUNT_UNAVAILABLE"
    title = "Account unavailable"


class AccountMismatchError(TenantContextError):
    status = 403
    code = "ACCOUNT_MISMATCH"
    title = "Account mismatch"


class AccountForbiddenError(TenantContextError):
    status = 403
    code = "ACCOUNT_FORBIDDEN"
    title = "Account forbidden"


class TenantContextRequiredError(TenantContextError):
    status = 400
    code = "ACCOUNT_CONTEXT_REQUIRED"
    title = "Tenant context required"


class TenantContextMismatchError(TenantContextError):
    status = 403
    code = "ACCOUNT_MISMATCH"
    title = "Tenant context mismatch"
