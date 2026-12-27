"""Pure ports for pricing and credential resolution (seam for B4)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True, slots=True)
class ResolvedCredential:
    provider_key: str
    base_url: str
    api_key: str
    model: str | None = None
    source: str = "tenant"


class PricingQuotePort(Protocol):
    def quote(
        self,
        *,
        operation: str,
        model: str,
        units: Mapping[str, Any],
        resolution: str | None = None,
        enforce_cost_cap: bool = True,
        usage_estimated: bool = False,
    ) -> dict[str, Any]: ...


class CredentialResolverPort(Protocol):
    async def resolve(
        self,
        provider_key: str,
        *,
        allow_managed_fallback: bool = False,
    ) -> ResolvedCredential | None: ...
