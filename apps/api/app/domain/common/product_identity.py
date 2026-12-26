from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

_REQUIRED_KEYS: tuple[str, ...] = (
    "display_name_zh",
    "display_name_en",
    "slug",
    "short_mark",
    "api_name_suffix",
    "service_suffix",
    "description_zh",
)


@dataclass(frozen=True, slots=True)
class ProductIdentity:
    display_name_zh: str
    display_name_en: str
    slug: str
    short_mark: str
    api_name_suffix: str
    service_suffix: str
    description_zh: str

    @property
    def api_app_name(self) -> str:
        return f"{self.display_name_en} {self.api_name_suffix}".strip()

    @property
    def service_name(self) -> str:
        return f"{self.slug}-{self.service_suffix}".strip("-")

    @property
    def default_cos_prefix(self) -> str:
        return f"{self.slug}/media"

    def default_user_agent(self, version: str) -> str:
        return f"{self.slug}/{version.strip() or '0.1.0'}"


def find_product_identity_path(start: Path | None = None) -> Path:
    """Locate the single repository-root config/product-identity.json."""
    anchor = (start or Path(__file__)).resolve()
    candidates = [anchor, *anchor.parents]
    for directory in candidates:
        candidate = directory / "config" / "product-identity.json"
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(
        "Could not locate config/product-identity.json from "
        f"{anchor}. Ensure Docker builds include config/product-identity.json."
    )


@lru_cache(maxsize=1)
def load_product_identity() -> ProductIdentity:
    path = find_product_identity_path()
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise TypeError(f"{path} must contain a JSON object.")
    values: dict[str, str] = {}
    for key in _REQUIRED_KEYS:
        val = raw.get(key)
        if not isinstance(val, str) or not val.strip():
            raise ValueError(f"{path} field {key!r} must be a non-empty string.")
        values[key] = val.strip()
    return ProductIdentity(**values)
