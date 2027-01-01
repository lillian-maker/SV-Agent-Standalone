from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol


@dataclass(frozen=True, slots=True)
class TransitionSpec:
    transition_type: str = "none"
    duration_seconds: float = 0.0


@dataclass(frozen=True, slots=True)
class TimedAudioTrack:
    path: Path
    start_seconds: float
    duration_seconds: float | None = None
    volume: float = 1.0


@dataclass(frozen=True, slots=True)
class MediaAssemblyRequest:
    clips: tuple[Path, ...]
    output_path: Path
    width: int = 720
    height: int = 1280
    fps: int = 30
    voiceover_path: Path | None = None
    music_path: Path | None = None
    subtitles_path: Path | None = None
    voiceover_volume: float = 1.0
    music_volume: float = 0.2
    clip_durations: tuple[float, ...] = ()
    transitions: tuple[TransitionSpec, ...] = ()
    shot_audio_tracks: tuple[TimedAudioTrack, ...] = ()
    enable_music_ducking: bool = True
    music_fade_in_seconds: float = 0.5
    music_fade_out_seconds: float = 1.0
    fit_mode: Literal["pad", "crop", "blur_pad"] = "pad"
    crop_anchor: Literal["center", "top", "bottom"] = "center"
    subtitle_locale: str = "zh-CN"
    ai_disclosure_metadata: dict[str, str] | None = None
    ai_disclosure_badge_text: str | None = None
    preserve_clip_audio_indices: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class MediaAssemblyResult:
    path: Path
    sha256: str
    size_bytes: int
    duration_seconds: float | None
    width: int | None
    height: int | None
    video_codec: str | None
    has_audio: bool | None


class MediaAssemblyError(Exception):
    code = "MEDIA_ASSEMBLY_ERROR"


class MediaAssembler(Protocol):
    async def compose(self, request: MediaAssemblyRequest) -> MediaAssemblyResult: ...
