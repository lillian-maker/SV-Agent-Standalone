"""Background music catalog tagged by market_code with zero-cost local synthesis presets (W6-I3).

Per W6-Q1 v1.2 §3.5.1:
- Development, automated tests, and Q2 blind tests NEVER download external audio and NEVER
  commit audio binaries into the repository.
- Built-in entries use deterministic FFmpeg ``aevalsrc`` synthesis presets. Operators may
  optionally supply local CC0 audio files via ``brief["music_path"]`` or ``local_bgm_dir``.
- When a project has no BGM selected, ``resolve_project_music_selection`` returns ``None`` so
  legacy/default assembly stays byte-for-byte unchanged.
"""

from __future__ import annotations

import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

MusicSourceKind = Literal["local_synth", "local_cc0_file"]

DEFAULT_MUSIC_VOLUME = 0.18
DEFAULT_ENABLE_MUSIC_DUCKING = True
DEFAULT_MUSIC_FADE_IN_SECONDS = 0.3
DEFAULT_MUSIC_FADE_OUT_SECONDS = 0.8


@dataclass(frozen=True, slots=True)
class MusicTrackEntry:
    track_id: str
    title: str
    market_codes: tuple[str, ...]
    mood: str
    category_tags: tuple[str, ...]
    bpm: int
    source_kind: MusicSourceKind
    license_tag: str
    chord_freqs_hz: tuple[float, ...]
    filename: str | None = None


@dataclass(frozen=True, slots=True)
class MusicMixSettings:
    music_volume: float = DEFAULT_MUSIC_VOLUME
    enable_music_ducking: bool = DEFAULT_ENABLE_MUSIC_DUCKING
    music_fade_in_seconds: float = DEFAULT_MUSIC_FADE_IN_SECONDS
    music_fade_out_seconds: float = DEFAULT_MUSIC_FADE_OUT_SECONDS


MUSIC_CATALOG: tuple[MusicTrackEntry, ...] = (
    MusicTrackEntry(
        track_id="cc0_bright_acoustic_112",
        title="Bright Acoustic Bed (112 BPM)",
        market_codes=("US", "CA", "GB", "GLOBAL"),
        mood="bright",
        category_tags=("home", "kitchen", "bottle_washer", "utility", "demo"),
        bpm=112,
        source_kind="local_synth",
        license_tag="CC0-1.0 / local-aevalsrc",
        chord_freqs_hz=(261.63, 329.63, 392.00, 493.88),
        filename="cc0_bright_acoustic_112.wav",
    ),
    MusicTrackEntry(
        track_id="cc0_warm_indie_106",
        title="Warm Indie Pulse (106 BPM)",
        market_codes=("US", "CA", "GB", "GLOBAL"),
        mood="warm",
        category_tags=("maternity", "lifestyle", "wearable", "calm"),
        bpm=106,
        source_kind="local_synth",
        license_tag="CC0-1.0 / local-aevalsrc",
        chord_freqs_hz=(220.00, 261.63, 329.63, 392.00),
        filename="cc0_warm_indie_106.wav",
    ),
    MusicTrackEntry(
        track_id="cc0_cn_bright_pop_116",
        title="CN Bright Pop Bed (116 BPM)",
        market_codes=("CN", "GLOBAL"),
        mood="bright",
        category_tags=("douyin", "xiaohongshu", "ecommerce", "demo"),
        bpm=116,
        source_kind="local_synth",
        license_tag="CC0-1.0 / local-aevalsrc",
        chord_freqs_hz=(293.66, 369.99, 440.00, 554.37),
        filename="cc0_cn_bright_pop_116.wav",
    ),
)

_TRACK_BY_ID: dict[str, MusicTrackEntry] = {entry.track_id: entry for entry in MUSIC_CATALOG}


def list_music_tracks(
    *,
    market_code: str | None = None,
    mood: str | None = None,
    category_tag: str | None = None,
) -> tuple[MusicTrackEntry, ...]:
    """Filter music catalog entries by ISO market code, mood, and optional category tag."""
    norm_market = (market_code or "").strip().upper()
    norm_mood = (mood or "").strip().lower()
    norm_tag = (category_tag or "").strip().lower()
    results: list[MusicTrackEntry] = []
    for entry in MUSIC_CATALOG:
        if norm_market and norm_market not in entry.market_codes and "GLOBAL" not in entry.market_codes:
            continue
        if norm_mood and entry.mood.lower() != norm_mood:
            continue
        if norm_tag and norm_tag not in {t.lower() for t in entry.category_tags}:
            continue
        results.append(entry)
    return tuple(results)


def get_music_track(track_id: str) -> MusicTrackEntry | None:
    return _TRACK_BY_ID.get((track_id or "").strip())


def select_music_track(
    *,
    track_id: str | None = None,
    market_code: str | None = None,
    mood: str | None = None,
    category_tag: str | None = None,
) -> MusicTrackEntry | None:
    """Resolve a single music track by explicit track_id or market/mood/category preference."""
    if track_id:
        return get_music_track(track_id)
    matches = list_music_tracks(
        market_code=market_code,
        mood=mood,
        category_tag=category_tag,
    )
    if matches:
        return matches[0]
    fallback = list_music_tracks(market_code=market_code)
    return fallback[0] if fallback else (MUSIC_CATALOG[0] if MUSIC_CATALOG else None)


def build_synthetic_bgm_filter(
    track: MusicTrackEntry,
    *,
    duration_seconds: float,
    sample_rate: int = 48000,
) -> str:
    """Build a deterministic FFmpeg ``aevalsrc`` soft chord-pulse filter expression.

    Produces a pleasant low-frequency chord progression with a gentle BPM pulse envelope
    suitable for automated ducking tests and zero-cost offline preview beds.
    """
    dur = max(1.0, float(duration_seconds))
    beat_hz = max(0.5, float(track.bpm) / 60.0)
    f0, f1, f2, f3 = track.chord_freqs_hz
    # Subtle sidechain-friendly steady warm bed with gentle rhythmic pulse.
    mono_expr = (
        f"(0.22*sin(2*PI*{f0:.2f}*t)+0.18*sin(2*PI*{f1:.2f}*t)"
        f"+0.14*sin(2*PI*{f2:.2f}*t)+0.10*sin(2*PI*{f3:.2f}*t))"
        f"*(0.65+0.35*abs(sin(PI*{beat_hz:.4f}*t)))"
    )
    return f"aevalsrc='{mono_expr}|{mono_expr}':s={sample_rate}:d={dur:.3f}"


def synthesize_local_bgm_sync(
    track: MusicTrackEntry,
    output_path: Path,
    *,
    duration_seconds: float,
    ffmpeg_path: str = "ffmpeg",
    sample_rate: int = 48000,
    timeout_seconds: float = 30.0,
) -> Path:
    """Synthesize a deterministic local WAV bed using FFmpeg ``aevalsrc`` (zero network calls)."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    expr = build_synthetic_bgm_filter(
        track,
        duration_seconds=duration_seconds,
        sample_rate=sample_rate,
    )
    proc = subprocess.run(
        [
            ffmpeg_path,
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            expr,
            "-c:a",
            "pcm_s16le",
            "-ar",
            str(sample_rate),
            "-ac",
            "2",
            str(output_path),
        ],
        capture_output=True,
        text=True,
        timeout=timeout_seconds,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"ffmpeg failed to synthesize local BGM (exit {proc.returncode}): "
            f"{(proc.stderr or '').strip()[:500]}"
        )
    return output_path


def _parse_float(value: object, *, default: float, min_val: float, max_val: float) -> float:
    if value is None or isinstance(value, bool):
        return default
    try:
        parsed = float(str(value).strip())
    except ValueError:
        return default
    return max(min_val, min(max_val, parsed))


def parse_music_mix_settings(brief: Mapping[str, Any] | None) -> MusicMixSettings:
    """Read mix parameters from project brief using W6-Q1 v1.2 §3.5.1 defaults."""
    data = brief if isinstance(brief, Mapping) else {}
    raw_enable = data.get("enable_background_music")
    enable_duck = (
        bool(data["enable_music_ducking"])
        if "enable_music_ducking" in data and isinstance(data["enable_music_ducking"], bool)
        else (DEFAULT_ENABLE_MUSIC_DUCKING if raw_enable is None else bool(raw_enable))
    )
    return MusicMixSettings(
        music_volume=_parse_float(
            data.get("music_volume"),
            default=DEFAULT_MUSIC_VOLUME,
            min_val=0.0,
            max_val=1.0,
        ),
        enable_music_ducking=enable_duck,
        music_fade_in_seconds=_parse_float(
            data.get("music_fade_in_seconds"),
            default=DEFAULT_MUSIC_FADE_IN_SECONDS,
            min_val=0.0,
            max_val=5.0,
        ),
        music_fade_out_seconds=_parse_float(
            data.get("music_fade_out_seconds"),
            default=DEFAULT_MUSIC_FADE_OUT_SECONDS,
            min_val=0.0,
            max_val=5.0,
        ),
    )


def resolve_project_music_selection(
    *,
    brief: Mapping[str, Any] | None,
    work_dir: Path,
    duration_seconds: float,
    local_bgm_dir: Path | None = None,
    ffmpeg_path: str = "ffmpeg",
) -> tuple[Path | None, MusicMixSettings]:
    """Resolve optional BGM file path and mix settings from a project brief.

    Compatibility rule: when neither an explicit ``music_path``/``bgm_path`` nor a
    ``music_track_id``/``bgm_track_id`` is set (or ``enable_background_music`` is ``False``),
    returns ``(None, mix_settings)`` so legacy assembly behavior stays unchanged.
    """
    data = brief if isinstance(brief, Mapping) else {}
    mix = parse_music_mix_settings(data)
    if data.get("enable_background_music") is False:
        return None, mix

    raw_path = data.get("music_path") or data.get("bgm_path")
    if isinstance(raw_path, str) and raw_path.strip():
        candidate = Path(raw_path.strip()).expanduser()
        if candidate.is_file():
            return candidate.resolve(), mix
        return None, mix

    raw_track_id = data.get("music_track_id") or data.get("bgm_track_id")
    if not (isinstance(raw_track_id, str) and raw_track_id.strip()):
        return None, mix

    market_code = str(data.get("target_region") or data.get("market_code") or "").strip().upper() or None
    track = select_music_track(track_id=raw_track_id.strip(), market_code=market_code)
    if track is None:
        return None, mix

    if local_bgm_dir is not None and track.filename:
        local_file = (local_bgm_dir / track.filename).resolve()
        if local_file.is_file():
            return local_file, mix

    synth_path = (work_dir / "audio" / f"{track.track_id}.wav").resolve()
    if synth_path.is_file():
        return synth_path, mix
    synthesize_local_bgm_sync(
        track,
        synth_path,
        duration_seconds=max(1.0, float(duration_seconds) + 1.0),
        ffmpeg_path=ffmpeg_path,
    )
    return synth_path, mix
