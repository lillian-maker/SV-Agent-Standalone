"""Local FFmpeg endcard renderer for T6_STATIC_ENDCARD_PACKSHOT shots (zero model calls, W6-I2)."""

from __future__ import annotations

import hashlib
import tempfile
from dataclasses import dataclass
from pathlib import Path

from app.adapters.media._subprocess import MediaSubprocessTimeout, run_media_subprocess
from app.adapters.media.ffprobe import FfprobeMediaProbe
from app.ports.media_assembly import MediaAssemblyError
from app.ports.media_intake import DownloadedMedia, MediaProbe, MediaProbeError

DEFAULT_ENDCARD_FONT = "Noto Sans CJK SC"
_MAX_ENDCARD_DIM = 4096
_MAX_ENDCARD_FPS = 60
_MAX_ENDCARD_DURATION = 15.0


class EndcardRenderError(MediaAssemblyError):
    """Raised when a local T6 static endcard fails validation or FFmpeg rendering."""


@dataclass(frozen=True, slots=True)
class EndcardRenderRequest:
    image_path: Path
    output_path: Path
    duration_seconds: float = 4.0
    width: int = 720
    height: int = 1280
    fps: int = 30
    zoom_ratio: float = 0.04
    background_hex: str = "FAF8F5"
    headline_text: str | None = None
    cta_text: str | None = None
    font_name: str = DEFAULT_ENDCARD_FONT


@dataclass(frozen=True, slots=True)
class EndcardRenderResult:
    path: Path
    sha256: str
    size_bytes: int
    duration_seconds: float
    width: int
    height: int
    video_codec: str


def _escape_filter_path(path: Path) -> str:
    raw = str(path.resolve())
    if "\n" in raw or "\r" in raw:
        raise EndcardRenderError("Endcard path must not contain newline characters.")
    return (
        raw.replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("'", "\\'")
        .replace(",", "\\,")
        .replace("[", "\\[")
        .replace("]", "\\]")
    )


def _escape_ass_text(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace("{", "(")
        .replace("}", ")")
        .replace("\r", "")
        .replace("\n", "\\N")
    )


def _build_endcard_ass_content(request: EndcardRenderRequest) -> str:
    dur_sec = max(0.5, float(request.duration_seconds))
    mins, secs = divmod(dur_sec, 60.0)
    end_ts = f"0:{int(mins):02d}:{secs:05.2f}"
    font_headline = max(36, round(request.width * 0.062))
    font_cta = max(28, round(request.width * 0.048))
    margin_v_cta = max(120, round(request.height * 0.14))
    margin_v_top = max(80, round(request.height * 0.09))
    margin_lr = max(48, round(request.width * 0.08))
    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {request.width}",
        f"PlayResY: {request.height}",
        "WrapStyle: 0",
        "",
        "[V4+ Styles]",
        (
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
            "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, "
            "Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding"
        ),
        (
            f"Style: Headline,{request.font_name},{font_headline},&H00262626,&H00262626,"
            f"&H00FFFFFF,&H00000000,-1,0,0,0,100,100,0,0,1,2,0,8,{margin_lr},{margin_lr},{margin_v_top},1"
        ),
        (
            f"Style: CTA,{request.font_name},{font_cta},&H00FFFFFF,&H00FFFFFF,"
            f"&H002A2A2A,&H64000000,-1,0,0,0,100,100,0,0,1,3,2,2,{margin_lr},{margin_lr},{margin_v_cta},1"
        ),
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    if request.headline_text and request.headline_text.strip():
        lines.append(
            f"Dialogue: 0,0:00:00.00,{end_ts},Headline,,0,0,0,,{_escape_ass_text(request.headline_text.strip())}"
        )
    if request.cta_text and request.cta_text.strip():
        lines.append(
            f"Dialogue: 0,0:00:00.00,{end_ts},CTA,,0,0,0,,{_escape_ass_text(request.cta_text.strip())}"
        )
    return "\n".join(lines) + "\n"


def build_endcard_ffmpeg_args(
    request: EndcardRenderRequest,
    *,
    ass_path: Path | None = None,
) -> list[str]:
    """Build deterministic FFmpeg CLI arguments for a single-image subtle push-in endcard."""
    if not request.image_path.is_file():
        raise EndcardRenderError(f"Endcard source image not found: {request.image_path}")
    if (
        request.duration_seconds <= 0
        or request.duration_seconds > _MAX_ENDCARD_DURATION
    ):
        raise EndcardRenderError(
            f"Endcard duration must be in (0, {_MAX_ENDCARD_DURATION}], got {request.duration_seconds}."
        )
    if (
        request.width <= 0
        or request.height <= 0
        or request.width > _MAX_ENDCARD_DIM
        or request.height > _MAX_ENDCARD_DIM
    ):
        raise EndcardRenderError(
            f"Invalid endcard dimensions: {request.width}x{request.height}."
        )
    if request.fps <= 0 or request.fps > _MAX_ENDCARD_FPS:
        raise EndcardRenderError(f"Invalid endcard fps: {request.fps}.")

    src_path = str(request.image_path.resolve())
    out_path = str(request.output_path.resolve())
    if "\n" in src_path or "\r" in src_path or "\n" in out_path or "\r" in out_path:
        raise EndcardRenderError("Endcard paths cannot contain newline characters.")

    bg = request.background_hex.strip().lstrip("#") or "FAF8F5"
    if len(bg) != 6 or any(ch not in "0123456789abcdefABCDEF" for ch in bg):
        bg = "FAF8F5"

    frames = max(2, round(request.duration_seconds * request.fps))
    zoom = max(0.0, min(0.15, float(request.zoom_ratio)))
    up_w = request.width * 2
    up_h = request.height * 2

    vf_parts = [
        f"scale={up_w}:{up_h}:force_original_aspect_ratio=decrease",
        f"pad={up_w}:{up_h}:(ow-iw)/2:(oh-ih)/2:color=0x{bg}",
        "setsar=1",
        (
            f"zoompan=z='1+{zoom:.4f}*on/{frames}':"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
            f"d={frames}:s={request.width}x{request.height}:fps={request.fps}"
        ),
    ]
    if ass_path is not None:
        vf_parts.append(f"ass={_escape_filter_path(ass_path)}")
    vf_parts.append("format=yuv420p")

    return [
        "-y",
        "-loglevel",
        "error",
        "-i",
        src_path,
        "-vf",
        ",".join(vf_parts),
        "-t",
        f"{request.duration_seconds:.3f}",
        "-an",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "20",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        out_path,
    ]


class FfmpegEndcardRenderer:
    """Renders cleaned product images into subtle push-in 9:16 packshot endcards locally via FFmpeg."""

    def __init__(
        self,
        *,
        ffmpeg_path: str = "ffmpeg",
        probe: MediaProbe | None = None,
        timeout_seconds: float = 120.0,
    ) -> None:
        self.ffmpeg_path = ffmpeg_path
        self.probe = probe or FfprobeMediaProbe()
        self.timeout_seconds = timeout_seconds

    async def render(self, request: EndcardRenderRequest) -> EndcardRenderResult:
        request.output_path.parent.mkdir(parents=True, exist_ok=True)
        has_text = bool(
            (request.headline_text and request.headline_text.strip())
            or (request.cta_text and request.cta_text.strip())
        )
        temp_ass: Path | None = None
        try:
            if has_text:
                with tempfile.NamedTemporaryFile(
                    mode="w",
                    suffix=".ass",
                    encoding="utf-8",
                    delete=False,
                ) as handle:
                    handle.write(_build_endcard_ass_content(request))
                    temp_ass = Path(handle.name)
            args = build_endcard_ffmpeg_args(request, ass_path=temp_ass)
            try:
                returncode, _stdout, stderr = await run_media_subprocess(
                    self.ffmpeg_path,
                    args,
                    timeout_seconds=self.timeout_seconds,
                )
            except FileNotFoundError as exc:
                raise EndcardRenderError(f"FFmpeg executable not found: {self.ffmpeg_path}") from exc
            except MediaSubprocessTimeout as exc:
                raise EndcardRenderError(str(exc)) from exc
            if returncode != 0:
                detail = stderr.decode("utf-8", errors="replace").strip()[:500]
                raise EndcardRenderError(f"FFmpeg endcard render failed (rc={returncode}): {detail}")
        finally:
            if temp_ass is not None:
                temp_ass.unlink(missing_ok=True)

        if not request.output_path.is_file() or request.output_path.stat().st_size == 0:
            raise EndcardRenderError("FFmpeg produced an empty endcard video file.")
        raw_bytes = request.output_path.read_bytes()
        sha = hashlib.sha256(raw_bytes).hexdigest()
        size_bytes = len(raw_bytes)
        media = DownloadedMedia(
            path=request.output_path,
            sha256=sha,
            size_bytes=size_bytes,
            mime_type="video/mp4",
        )
        try:
            probed = await self.probe.probe(media)
        except MediaProbeError as exc:
            raise EndcardRenderError(f"Failed to probe rendered endcard: {exc}") from exc
        if (
            probed.duration_seconds is None
            or probed.width is None
            or probed.height is None
            or not probed.video_codec
        ):
            raise EndcardRenderError(
                "Rendered endcard probe returned incomplete video metadata."
            )
        return EndcardRenderResult(
            path=request.output_path,
            sha256=sha,
            size_bytes=size_bytes,
            duration_seconds=probed.duration_seconds,
            width=probed.width,
            height=probed.height,
            video_codec=probed.video_codec,
        )
