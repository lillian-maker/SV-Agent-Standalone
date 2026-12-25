from __future__ import annotations


class IdentityAuthError(Exception):
    """Typed authentication/authorization refusal aligned with Sage Epoch 1.4 codes."""

    def __init__(
        self,
        *,
        status: int,
        code: str,
        title: str,
        detail: str,
        reason: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(detail)
        self.status = status
        self.code = code
        self.title = title
        self.detail = detail
        self.reason = reason
        self.headers = dict(headers) if headers else None
