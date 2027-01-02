"""TikTok/Reels-style ASS subtitle generator with word-boundary wrapping and claim highlighting (W6-I3).

Pure domain module (zero I/O) aligned with W6-Q1 v1.2 §3.5.3 and §3.5.7:
- Canvas: PlayResX=1080, PlayResY=1920.
- TikTok/Reels default: pure white bold sans-serif (Noto Sans CJK SC), BorderStyle=1 (no opaque box),
  fine outline (3.5) + light shadow (2.0) or brand variant (1.5 / 3.0), MarginV=380, MarginR=160,
  MarginL=90, FontSize=62.
- Douyin/Xiaohongshu: FontSize=64; WeChat Channels (视频号): FontSize=74.
- English wraps strictly at word boundaries (<= 28-34 chars/line, never splits words mid-word).
- Chinese wraps at punctuation/semantic boundaries (<= 11-13 chars/line).
- Lightweight warm-yellow highlight (``{\\c&H0047E3FF&}``) applies ONLY to ``claim`` cues' core terms.
- Stripping ASS override tags preserves plain text so it passes ``fact_gate.validate_subtitle_cues``.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from app.domain.video.locales import DEFAULT_SUBTITLE_FONT_NAME, normalize_locale_bcp47

PLAY_RES_X = 1080
PLAY_RES_Y = 1920

PRIMARY_WHITE_ASS = "&H00FFFFFF"
HIGHLIGHT_WARM_YELLOW_ASS = "&H0047E3FF&"
OUTLINE_BLACK_ASS = "&H00000000"
BACK_TRANSPARENT_ASS = "&H00000000"

_ASS_TAG_RE = re.compile(r"\{[^}]*\}")
_DIALOGUE_LINE_RE = re.compile(r"^Dialogue:\s*[^,]*,([^,]*),([^,]*),[^,]*,[^,]*,[^,]*,[^,]*,[^,]*,[^,]*,(.*)$")
_ZH_BREAK_PUNCT = frozenset("，。！？；：、,.!?;: ")
_CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")

CueKind = Literal["connective", "claim", "cta", "dialogue"]
StyleVariant = Literal["demo", "brand", "skit_top"]


@dataclass(frozen=True, slots=True)
class SubtitleStyleProfile:
    platform: str
    font_name: str
    font_size: int
    primary_colour: str
    outline_colour: str
    back_colour: str
    bold: int
    border_style: int
    outline: float
    shadow: float
    alignment: int
    margin_l: int
    margin_r: int
    margin_v: int
    max_chars_en: int
    max_chars_zh: int


@dataclass(frozen=True, slots=True)
class SubtitleCue:
    start_seconds: float
    end_seconds: float
    text: str
    kind: CueKind = "claim"
    highlight_terms: tuple[str, ...] = ()


def resolve_subtitle_profile(
    platform: str | None = None,
    *,
    locale: str = "en-US",
    variant: StyleVariant = "demo",
    font_name: str = DEFAULT_SUBTITLE_FONT_NAME,
) -> SubtitleStyleProfile:
    """Select an ASS style profile by platform, locale, and visual variant."""
    norm_locale = normalize_locale_bcp47(locale)
    raw_platform = (platform or "").strip().lower()
    if not raw_platform:
        raw_platform = "douyin" if norm_locale == "zh-CN" else "tiktok"

    outline = 1.5 if variant == "brand" else 3.5
    shadow = 3.0 if variant == "brand" else 2.0
    alignment = 8 if variant == "skit_top" else 2
    margin_v = 280 if variant == "skit_top" else 380

    if raw_platform in {"wechat", "wechat_channels", "channels", "视频号"}:
        font_size = 74
        max_chars_zh = 11
        max_chars_en = 28
    elif raw_platform in {"douyin", "xiaohongshu", "xhs", "抖音", "小红书"}:
        font_size = 64
        max_chars_zh = 12
        max_chars_en = 30
    else:
        # tiktok / reels / default English short-form profile
        font_size = 62
        max_chars_zh = 12
        max_chars_en = 32

    return SubtitleStyleProfile(
        platform=raw_platform,
        font_name=font_name,
        font_size=font_size,
        primary_colour=PRIMARY_WHITE_ASS,
        outline_colour=OUTLINE_BLACK_ASS,
        back_colour=BACK_TRANSPARENT_ASS,
        bold=-1,
        border_style=1,
        outline=outline,
        shadow=shadow,
        alignment=alignment,
        margin_l=90,
        margin_r=160,
        margin_v=margin_v,
        max_chars_en=max_chars_en,
        max_chars_zh=max_chars_zh,
    )


def format_ass_timestamp(seconds: float) -> str:
    centiseconds = max(0, round(float(seconds) * 100))
    hours, rem = divmod(centiseconds, 360_000)
    minutes, rem = divmod(rem, 6_000)
    secs, cs = divmod(rem, 100)
    return f"{hours}:{minutes:02d}:{secs:02d}.{cs:02d}"


def parse_ass_timestamp(value: str) -> float:
    parts = value.strip().split(":")
    if len(parts) != 3:
        return 0.0
    hours = int(parts[0])
    minutes = int(parts[1])
    secs = float(parts[2])
    return round(hours * 3600 + minutes * 60 + secs, 3)


def wrap_english_subtitle(text: str, *, max_chars: int = 32) -> str:
    """Wrap English subtitle strictly on whitespace word boundaries (never splits a word)."""
    limit = max(10, int(max_chars))
    cleaned = " ".join(text.split())
    if not cleaned:
        return ""
    words = cleaned.split(" ")
    lines: list[str] = []
    current = words[0]
    for word in words[1:]:
        candidate = f"{current} {word}"
        if len(candidate) <= limit:
            current = candidate
        else:
            lines.append(current)
            current = word
    lines.append(current)
    return "\n".join(lines)


def wrap_chinese_subtitle(text: str, *, max_chars: int = 12) -> str:
    """Wrap Chinese subtitle along punctuation/semantic boundaries within max_chars."""
    limit = max(6, int(max_chars))
    cleaned = text.strip()
    if len(cleaned) <= limit:
        return cleaned
    lines: list[str] = []
    remaining = cleaned
    while len(remaining) > limit:
        # Prefer breaking cleanly after punctuation inside [limit//2, limit].
        cut = -1
        for idx in range(limit - 1, max(3, limit // 2) - 1, -1):
            if remaining[idx] in _ZH_BREAK_PUNCT:
                cut = idx + 1
                break
        if cut == -1:
            cut = limit
        lines.append(remaining[:cut])
        remaining = remaining[cut:]
    if remaining:
        lines.append(remaining)
    return "\n".join(lines)


def _is_cjk_dominant(text: str, *, locale: str) -> bool:
    if normalize_locale_bcp47(locale) == "zh-CN":
        return True
    return len(_CJK_RE.findall(text)) > max(1, len(text) // 4)


def _escape_ass_text(text: str) -> str:
    return text.replace("{", "(").replace("}", ")")


def highlight_claim_phrases(
    text: str,
    highlight_terms: Sequence[str],
    *,
    primary_colour: str = PRIMARY_WHITE_ASS,
    highlight_colour: str = HIGHLIGHT_WARM_YELLOW_ASS,
) -> str:
    """Apply lightweight warm-yellow colour override tags around exact claim substrings."""
    result = text
    norm_primary = primary_colour if primary_colour.endswith("&") else f"{primary_colour}&"
    norm_highlight = highlight_colour if highlight_colour.endswith("&") else f"{highlight_colour}&"
    # Longest phrases first to avoid partial overlapping wraps.
    terms = sorted(
        {term.strip() for term in highlight_terms if term and term.strip()},
        key=len,
        reverse=True,
    )
    for term in terms:
        pattern = re.compile(re.escape(term), re.IGNORECASE)
        if pattern.search(result):
            result = pattern.sub(
                lambda m: f"{{\\c{norm_highlight}}}{m.group(0)}{{\\c{norm_primary}}}",
                result,
                count=1,
            )
    return result


def strip_ass_tags(text: str) -> str:
    """Strip all ASS override tags and normalize line breaks back to plain text."""
    no_tags = _ASS_TAG_RE.sub("", text)
    if _CJK_RE.search(no_tags):
        # Preserve ASCII spaces inside mixed phrases while joining CJK line breaks seamlessly.
        lines = [part for part in re.split(r"\\N|\\n|\n", no_tags) if part != ""]
        if not lines:
            return ""
        joined = lines[0]
        for nxt in lines[1:]:
            if joined and nxt and joined[-1].isascii() and joined[-1].isalnum() and nxt[0].isascii() and nxt[0].isalnum():
                joined = f"{joined} {nxt}"
            else:
                joined = f"{joined}{nxt}"
        return joined.strip()
    return " ".join(re.split(r"\\N|\\n|\n", no_tags)).strip()


def extract_plain_cues_from_ass(ass_content: str) -> list[tuple[float, float, str]]:
    """Extract ``(start_seconds, end_seconds, plain_text)`` tuples from rendered ASS content."""
    cues: list[tuple[float, float, str]] = []
    for raw_line in ass_content.splitlines():
        match = _DIALOGUE_LINE_RE.match(raw_line.strip())
        if match is None:
            continue
        start = parse_ass_timestamp(match.group(1))
        end = parse_ass_timestamp(match.group(2))
        plain = strip_ass_tags(match.group(3))
        if plain and end >= start:
            cues.append((start, end, plain))
    return cues


def render_ass_subtitles(
    cues: Sequence[SubtitleCue],
    *,
    locale: str = "en-US",
    platform: str | None = None,
    variant: StyleVariant = "demo",
    font_name: str = DEFAULT_SUBTITLE_FONT_NAME,
    play_res_x: int = PLAY_RES_X,
    play_res_y: int = PLAY_RES_Y,
) -> str:
    """Render a full SSA/ASS v4+ subtitle script with platform-native TikTok/CN styling."""
    profile = resolve_subtitle_profile(
        platform,
        locale=locale,
        variant=variant,
        font_name=font_name,
    )
    outline_str = f"{profile.outline:g}"
    shadow_str = f"{profile.shadow:g}"
    header = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {play_res_x}",
        f"PlayResY: {play_res_y}",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        (
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
            "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
            "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
            "Alignment, MarginL, MarginR, MarginV, Encoding"
        ),
        (
            f"Style: Default,{profile.font_name},{profile.font_size},"
            f"{profile.primary_colour},{profile.primary_colour},"
            f"{profile.outline_colour},{profile.back_colour},"
            f"{profile.bold},0,0,0,100,100,0,0,"
            f"{profile.border_style},{outline_str},{shadow_str},"
            f"{profile.alignment},{profile.margin_l},{profile.margin_r},{profile.margin_v},1"
        ),
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    events: list[str] = []
    for cue in cues:
        clean = _escape_ass_text(cue.text.strip())
        if not clean:
            continue
        if _is_cjk_dominant(clean, locale=locale):
            wrapped = wrap_chinese_subtitle(clean, max_chars=profile.max_chars_zh)
        else:
            wrapped = wrap_english_subtitle(clean, max_chars=profile.max_chars_en)
        ass_text = wrapped.replace("\n", r"\N")
        if cue.kind == "claim" and cue.highlight_terms:
            # Apply highlight on the plain line segments (works cleanly when phrase doesn't cross \N).
            ass_text = highlight_claim_phrases(
                ass_text,
                cue.highlight_terms,
                primary_colour=profile.primary_colour,
            )
        events.append(
            f"Dialogue: 0,{format_ass_timestamp(cue.start_seconds)},"
            f"{format_ass_timestamp(cue.end_seconds)},Default,,0,0,0,,{ass_text}"
        )
    return "\n".join([*header, *events]) + "\n"
