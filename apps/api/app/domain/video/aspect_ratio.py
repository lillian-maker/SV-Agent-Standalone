"""Pure output dimension resolution and ffmpeg crop/pad filter helpers (B8 / AD-11)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

FitMode = Literal["pad", "crop", "blur_pad"]
CropAnchor = Literal["center", "top", "bottom"]

_STANDARD_DIMENSIONS_BY_RATIO: dict[str, tuple[int, int]] = {
    "9:16": (720, 1280),
    "16:9": (1280, 720),
    "1:1": (720, 720),
}

_HIGH_DIMENSIONS_BY_RATIO: dict[str, tuple[int, int]] = {
    "9:16": (1080, 1920),
    "16:9": (1920, 1080),
    "1:1": (1080, 1080),
}

ALLOWED_ASPECT_RATIOS: frozenset[str] = frozenset(_STANDARD_DIMENSIONS_BY_RATIO.keys())
ALLOWED_CROP_ANCHORS: frozenset[str] = frozenset({"center", "top", "bottom"})
ALLOWED_FIT_MODES: frozenset[str] = frozenset({"pad", "crop", "blur_pad"})


def is_opposite_orientation(
    source_width: int,
    source_height: int,
    target_width: int,
    target_height: int,
) -> bool:
    """Return True when source and target have opposite orientations (portrait <-> landscape)."""
    return (source_height > source_width and target_width > target_height) or (
        source_width > source_height and target_height > target_width
    )


def resolve_reframe_fit_mode(
    *,
    source_width: int,
    source_height: int,
    target_width: int,
    target_height: int,
) -> FitMode:
    """Use blur_pad for opposite orientations (9:16<->16:9); keep crop for same/square ratios."""
    if is_opposite_orientation(source_width, source_height, target_width, target_height):
        return "blur_pad"
    return "crop"


def resolve_clip_fit_mode(
    *,
    requested_fit_mode: FitMode,
    source_width: int | None,
    source_height: int | None,
    target_width: int,
    target_height: int,
) -> FitMode:
    """Upgrade default `pad` to `blur_pad` when a clip's orientation opposes the canvas.

    Explicit `crop` and `blur_pad` requests are preserved unchanged. Same-orientation,
    square (1:1), or unprobed clips keep `pad`.
    """
    if (
        requested_fit_mode == "pad"
        and source_width is not None
        and source_height is not None
        and source_width > 0
        and source_height > 0
        and is_opposite_orientation(source_width, source_height, target_width, target_height)
    ):
        return "blur_pad"
    return requested_fit_mode


def build_subtitle_force_style(
    *,
    font_name: str,
    width: int,
    height: int,
) -> str:
    """Build libass force_style keeping subtitle height ratio consistent across portrait/landscape.

    Libass normalizes SRT coordinates to PlayResY=288; slightly larger FontSize in landscape
    prevents subtitles from shrinking visually when reframing 9:16 -> 16:9.
    """
    font_size = 20 if width > height else 18
    return (
        f"FontName={font_name},FontSize={font_size},"
        "Alignment=2,MarginV=18,MarginL=16,MarginR=16,"
        "Outline=1.5,Shadow=0.5,WrapStyle=0"
    )


def _positive_int_or_none(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, float):
        parsed = int(value)
        return parsed if parsed > 0 else None
    if isinstance(value, str) and value.strip():
        try:
            parsed = int(value.strip())
        except ValueError:
            return None
        return parsed if parsed > 0 else None
    return None


def resolve_output_dimensions(
    brief: Mapping[str, Any] | None,
    *,
    aspect_ratio: str | None = None,
    quality_tier: str | None = None,
) -> tuple[int, int]:
    """Derive canonical output (width, height) from explicit brief values or aspect_ratio.

    Fixes the B8 item #2 defect where missing brief.width/height always defaulted to 720x1280
    even for 16:9 or 1:1 projects.
    """
    src = brief or {}
    explicit_w = _positive_int_or_none(src.get("width"))
    explicit_h = _positive_int_or_none(src.get("height"))
    if explicit_w is not None and explicit_h is not None:
        return explicit_w, explicit_h

    ratio = (aspect_ratio or str(src.get("aspect_ratio") or "9:16")).strip() or "9:16"
    tier = (quality_tier or str(src.get("quality_tier") or "standard")).strip().lower()
    table = (
        _HIGH_DIMENSIONS_BY_RATIO
        if tier in {"high", "2k", "4k", "1080p"}
        else _STANDARD_DIMENSIONS_BY_RATIO
    )
    default_w, default_h = table.get(ratio, table["9:16"])
    return (explicit_w or default_w, explicit_h or default_h)


def build_video_fit_filter(
    *,
    width: int,
    height: int,
    fit_mode: FitMode = "pad",
    crop_anchor: CropAnchor = "center",
) -> str:
    """Build ffmpeg scale+pad, scale+crop, or blur-background fill filter string."""
    if fit_mode == "blur_pad":
        return (
            "split=2[bg][fg];"
            f"[bg]scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height}:(iw-ow)/2:(ih-oh)/2,gblur=sigma=20[bgb];"
            f"[fg]scale={width}:{height}:force_original_aspect_ratio=decrease[fgs];"
            "[bgb][fgs]overlay=(W-w)/2:(H-h)/2,setsar=1"
        )
    if fit_mode == "crop":
        if crop_anchor == "top":
            y_expr = "0"
        elif crop_anchor == "bottom":
            y_expr = "ih-oh"
        else:
            y_expr = "(ih-oh)/2"
        return (
            f"scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height}:(iw-ow)/2:{y_expr},setsar=1"
        )
    return (
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1"
    )
