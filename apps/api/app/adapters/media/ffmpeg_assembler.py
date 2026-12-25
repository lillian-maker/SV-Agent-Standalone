import hashlib
import shutil
import tempfile
from pathlib import Path

from app.adapters.media._subprocess import MediaSubprocessTimeout, run_media_subprocess
from app.adapters.media.ffprobe import FfprobeMediaProbe
from app.ports.media_assembly import (
    MediaAssembler,
    MediaAssemblyError,
    MediaAssemblyRequest,
    MediaAssemblyResult,
)
from app.ports.media_intake import DownloadedMedia, MediaProbe, MediaProbeError

_ALLOWED_SUBTITLE_SUFFIXES: frozenset[str] = frozenset({".srt", ".ass", ".ssa", ".vtt"})
_MAX_OUTPUT_WIDTH = 4096
_MAX_OUTPUT_HEIGHT = 4096
_MAX_OUTPUT_FPS = 120


def _assert_safe_path(path: Path) -> Path:
    raw = str(path.resolve())
    if "\n" in raw or "\r" in raw:
        raise MediaAssemblyError("Media input paths cannot contain newline characters.")
    return Path(raw)


class FfmpegMediaAssembler(MediaAssembler):
    def __init__(
        self,
        *,
        ffmpeg_path: str = "ffmpeg",
        probe: MediaProbe | None = None,
        timeout_seconds: float = 300.0,
        filter_check_timeout_seconds: float = 10.0,
    ) -> None:
        self.ffmpeg_path = ffmpeg_path
        self.probe = probe or FfprobeMediaProbe()
        self.timeout_seconds = timeout_seconds
        self.filter_check_timeout_seconds = filter_check_timeout_seconds
        self._filters: str | None = None

    async def compose(self, request: MediaAssemblyRequest) -> MediaAssemblyResult:
        self._validate(request)
        output_path = _assert_safe_path(request.output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        work_dir = Path(tempfile.mkdtemp(prefix=".compose-", dir=output_path.parent))
        try:
            normalized = await self._normalize_clips(request, work_dir)
            silent = work_dir / "silent.mp4"
            await self._concat(normalized, work_dir / "concat.txt", silent)
            await self._add_audio_and_subtitles(request, silent, work_dir, output_path)
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)
        return await self._result(output_path)

    def _validate(self, request: MediaAssemblyRequest) -> None:
        if not request.clips:
            raise MediaAssemblyError("At least one clip is required.")
        if (
            isinstance(request.width, bool)
            or isinstance(request.height, bool)
            or isinstance(request.fps, bool)
            or request.width < 16
            or request.height < 16
            or request.width > _MAX_OUTPUT_WIDTH
            or request.height > _MAX_OUTPUT_HEIGHT
            or request.fps < 1
            or request.fps > _MAX_OUTPUT_FPS
        ):
            raise MediaAssemblyError("Invalid output dimensions or frame rate.")
        for clip in request.clips:
            if not clip.is_file():
                raise MediaAssemblyError(f"Clip does not exist: {clip.name}")
            _assert_safe_path(clip)
        for optional in (
            request.voiceover_path,
            request.music_path,
            request.subtitles_path,
        ):
            if optional is not None:
                if not optional.is_file():
                    raise MediaAssemblyError(f"Input does not exist: {optional.name}")
                _assert_safe_path(optional)
        if request.subtitles_path is not None:
            suffix = request.subtitles_path.suffix.lower()
            if suffix not in _ALLOWED_SUBTITLE_SUFFIXES:
                raise MediaAssemblyError(
                    f"Unsupported subtitle format: {suffix or '(none)'}"
                )

    async def _normalize_clips(self, request: MediaAssemblyRequest, work_dir: Path) -> list[Path]:
        scale = (
            f"scale={request.width}:{request.height}:"
            "force_original_aspect_ratio=decrease,"
            f"pad={request.width}:{request.height}:(ow-iw)/2:(oh-ih)/2,setsar=1"
        )
        normalized: list[Path] = []
        for index, clip in enumerate(request.clips):
            target = work_dir / f"clip-{index}.mp4"
            await self._run(
                [
                    "-y",
                    "-loglevel",
                    "error",
                    "-protocol_whitelist",
                    "file",
                    "-i",
                    str(_assert_safe_path(clip)),
                    "-vf",
                    scale,
                    "-r",
                    str(request.fps),
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-pix_fmt",
                    "yuv420p",
                    "-an",
                    "--",
                    str(target),
                ]
            )
            normalized.append(target)
        return normalized

    async def _concat(self, clips: list[Path], list_path: Path, output_path: Path) -> None:
        lines = []
        for clip in clips:
            resolved = str(_assert_safe_path(clip))
            escaped = resolved.replace("'", "'\\''")
            lines.append(f"file '{escaped}'")
        list_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        await self._run(
            [
                "-y",
                "-loglevel",
                "error",
                "-protocol_whitelist",
                "file",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(list_path),
                "-c",
                "copy",
                "--",
                str(output_path),
            ]
        )

    async def _add_audio_and_subtitles(
        self,
        request: MediaAssemblyRequest,
        silent_path: Path,
        work_dir: Path,
        output_path: Path,
    ) -> None:
        args = [
            "-y",
            "-loglevel",
            "error",
            "-protocol_whitelist",
            "file",
            "-i",
            str(_assert_safe_path(silent_path)),
        ]
        input_index = 1
        audio_specs: list[tuple[str, str]] = []
        if request.voiceover_path is not None:
            args.extend(
                [
                    "-protocol_whitelist",
                    "file",
                    "-i",
                    str(_assert_safe_path(request.voiceover_path)),
                ]
            )
            audio_specs.append((f"[{input_index}:a]volume={request.voiceover_volume}", "[vo]"))
            input_index += 1
        if request.music_path is not None:
            args.extend(
                [
                    "-protocol_whitelist",
                    "file",
                    "-i",
                    str(_assert_safe_path(request.music_path)),
                ]
            )
            audio_specs.append((f"[{input_index}:a]volume={request.music_volume}", "[music]"))
            input_index += 1

        video_filter = ""
        if request.subtitles_path is not None:
            if not await self._supports_filter("subtitles"):
                raise MediaAssemblyError(
                    "This ffmpeg build does not include the subtitles filter (libass)."
                )
            suffix = request.subtitles_path.suffix.lower()
            if suffix not in _ALLOWED_SUBTITLE_SUFFIXES:
                raise MediaAssemblyError(
                    f"Unsupported subtitle format: {suffix or '(none)'}"
                )
            subtitle_name = f"subs{suffix}"
            shutil.copyfile(request.subtitles_path, work_dir / subtitle_name)
            video_filter = f"subtitles=filename={subtitle_name}"

        if audio_specs:
            try:
                probe = await self.probe.probe(
                    DownloadedMedia(
                        path=silent_path,
                        sha256="",
                        size_bytes=0,
                        mime_type="video/mp4",
                    )
                )
            except MediaProbeError as exc:
                raise MediaAssemblyError(
                    "Could not determine the video duration for audio mixing."
                ) from exc
            if probe.duration_seconds is None:
                raise MediaAssemblyError("The concatenated video has no readable duration.")
            if len(audio_specs) == 1:
                filter_expression, _label = audio_specs[0]
                chain = f"{filter_expression},apad[aout]"
            else:
                labelled = [
                    f"{filter_expression}{label}" for filter_expression, label in audio_specs
                ]
                labels = "".join(label for _expression, label in audio_specs)
                chain = (
                    ";".join(labelled)
                    + ";"
                    + labels
                    + "amix=inputs=2:duration=longest:dropout_transition=2,apad[aout]"
                )
            args.extend(["-filter_complex", chain, "-map", "0:v", "-map", "[aout]"])
            args.extend(
                [
                    "-c:a",
                    "aac",
                    "-b:a",
                    "192k",
                    "-t",
                    f"{probe.duration_seconds:.3f}",
                ]
            )
        else:
            args.extend(["-map", "0:v", "-an"])

        if video_filter:
            args.extend(["-vf", video_filter])
            args.extend(["-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p"])
        else:
            args.extend(["-c:v", "copy"])
        args.extend(["-movflags", "+faststart", "--", str(output_path)])
        await self._run(args, cwd=work_dir)

    async def _supports_filter(self, name: str) -> bool:
        if self._filters is None:
            try:
                _returncode, stdout, _stderr = await run_media_subprocess(
                    self.ffmpeg_path,
                    ["-hide_banner", "-filters"],
                    timeout_seconds=self.filter_check_timeout_seconds,
                )
            except FileNotFoundError as exc:
                raise MediaAssemblyError("ffmpeg is not installed.") from exc
            except MediaSubprocessTimeout as exc:
                raise MediaAssemblyError(
                    "ffmpeg timed out while listing available filters."
                ) from exc
            self._filters = stdout.decode("utf-8", "ignore")
        return name in self._filters

    async def _run(self, args: list[str], *, cwd: Path | None = None) -> None:
        try:
            returncode, _stdout, stderr = await run_media_subprocess(
                self.ffmpeg_path,
                args,
                timeout_seconds=self.timeout_seconds,
                cwd=cwd,
            )
        except FileNotFoundError as exc:
            raise MediaAssemblyError("ffmpeg is not installed.") from exc
        except MediaSubprocessTimeout as exc:
            raise MediaAssemblyError("ffmpeg timed out during media assembly.") from exc
        if returncode != 0:
            message = stderr.decode("utf-8", "ignore")[-2000:].strip()
            raise MediaAssemblyError(
                f"ffmpeg failed with exit code {returncode}: {message}"
            )

    async def _result(self, output_path: Path) -> MediaAssemblyResult:
        digest = hashlib.sha256()
        size = 0
        with output_path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
                size += len(chunk)
        media = DownloadedMedia(
            path=output_path,
            sha256=digest.hexdigest(),
            size_bytes=size,
            mime_type="video/mp4",
        )
        probe = await self.probe.probe(media)
        return MediaAssemblyResult(
            path=output_path,
            sha256=media.sha256,
            size_bytes=size,
            duration_seconds=probe.duration_seconds,
            width=probe.width,
            height=probe.height,
            video_codec=probe.video_codec,
            has_audio=probe.has_audio,
        )
