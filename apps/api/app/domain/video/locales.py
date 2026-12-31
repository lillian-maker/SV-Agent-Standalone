"""BCP-47 locale normalization, supported-locale gating, and ISO-3166-1 alpha-2 region rules (B9)."""

from __future__ import annotations

import re

DEFAULT_SUBTITLE_FONT_NAME = "Noto Sans CJK SC"

_BCP47_ALIAS_MAP: dict[str, str] = {
    "zh": "zh-CN",
    "zh-cn": "zh-CN",
    "zh-hans": "zh-CN",
    "zh-hans-cn": "zh-CN",
    "en": "en-US",
    "en-us": "en-US",
}

_ISO_ALPHA2_RE = re.compile(r"^[A-Z]{2}$")

# Strictly ISO-3166-1 alpha-2 country codes plus GLOBAL (NO non-country codes such as EU).
# Note: kept small & exact for currently recognized regions; validated strictly by alpha-2 format.
_DISALLOWED_NON_COUNTRY_CODES: frozenset[str] = frozenset({"EU", "APAC", "EMEA", "LATAM", "NA", "SEA"})

# Q-T8: first batch supports zh-CN and en-US reusing the existing Noto Sans CJK SC font
# (contains Latin glyphs; Dockerfile is NOT modified).
LOCALE_FONT_SPECS: dict[str, tuple[str, str]] = {
    "zh-CN": (DEFAULT_SUBTITLE_FONT_NAME, "zh"),
    "en-US": (DEFAULT_SUBTITLE_FONT_NAME, "en"),
}


class LocaleNotSupportedError(ValueError):
    code = "LOCALE_NOT_SUPPORTED"


class TargetRegionRequiredError(ValueError):
    code = "TALENT_LICENSE_REGION_REQUIRED"


class TargetRegionInvalidError(ValueError):
    code = "TALENT_LICENSE_REGION_INVALID"


class TargetRegionNotEnabledError(ValueError):
    code = "TARGET_REGION_NOT_ENABLED"
    http_status = 422


def normalize_locale_bcp47(raw: str | None, *, default: str = "zh-CN") -> str:
    """Normalize short language tags (e.g. B7 'en') to canonical BCP-47 form."""
    if raw is None or not str(raw).strip():
        return default
    cleaned = str(raw).strip().replace("_", "-")
    aliased = _BCP47_ALIAS_MAP.get(cleaned.lower())
    if aliased is not None:
        return aliased
    parts = [p for p in cleaned.split("-") if p]
    if len(parts) == 1:
        return parts[0].lower()
    if len(parts) == 2:
        return f"{parts[0].lower()}-{parts[1].upper()}"
    return "-".join([parts[0].lower(), *parts[1:]])


def validate_supported_dubbing_locale(
    raw: str | None,
    *,
    supported_locales: tuple[str, ...] | None = None,
) -> str:
    """Validate that the normalized BCP-47 locale is enabled in REM_DUBBING_SUPPORTED_LOCALES."""
    if raw is None or not str(raw).strip():
        raise LocaleNotSupportedError("Target locale must not be empty.")
    normalized = normalize_locale_bcp47(raw)
    if supported_locales is None:
        from app.settings import settings

        allowed = {normalize_locale_bcp47(item) for item in settings.parsed_dubbing_supported_locales()}
    else:
        allowed = {normalize_locale_bcp47(item) for item in supported_locales}
    if normalized not in allowed:
        raise LocaleNotSupportedError(
            f"Locale {normalized!r} is not enabled in REM_DUBBING_SUPPORTED_LOCALES "
            f"(supported: {sorted(allowed)})."
        )
    return normalized


def validate_target_region(raw: str | None, *, required: bool = True) -> str | None:
    """Validate ISO-3166-1 alpha-2 country code or GLOBAL; forbid missing when required."""
    if raw is None or not str(raw).strip():
        if required:
            raise TargetRegionRequiredError(
                "target_region is required when referencing licensed avatar or voice assets."
            )
        return None
    normalized = str(raw).strip().upper()
    if normalized == "GLOBAL":
        return "GLOBAL"
    if normalized in _DISALLOWED_NON_COUNTRY_CODES or not _ISO_ALPHA2_RE.fullmatch(normalized):
        raise TargetRegionInvalidError(
            f"target_region {raw!r} must be an ISO-3166-1 alpha-2 country code (e.g. CN, US) or GLOBAL."
        )
    return normalized


def validate_enabled_target_region(
    raw: str | None,
    *,
    required: bool = True,
    enabled_regions: tuple[str, ...] | None = None,
) -> str | None:
    """Validate target_region format AND ensure it is enabled in REM_AVATAR_DUBBING_ENABLED_TARGET_REGIONS."""
    normalized = validate_target_region(raw, required=required)
    if normalized is None:
        return None
    if enabled_regions is None:
        from app.settings import settings

        allowed = {item.strip().upper() for item in settings.parsed_avatar_dubbing_enabled_target_regions()}
    else:
        allowed = {item.strip().upper() for item in enabled_regions}
    if normalized not in allowed:
        raise TargetRegionNotEnabledError(
            f"target_region {normalized!r} is not enabled for avatar/multilingual delivery "
            f"(enabled: {sorted(allowed)})."
        )
    return normalized


def subtitle_font_spec_for_locale(locale: str) -> tuple[str, str]:
    """Return (font_family, fontconfig_lang_tag) for an enabled BCP-47 locale."""
    normalized = normalize_locale_bcp47(locale)
    spec = LOCALE_FONT_SPECS.get(normalized)
    if spec is None:
        raise LocaleNotSupportedError(
            f"No subtitle font spec configured for locale {normalized!r}."
        )
    return spec
