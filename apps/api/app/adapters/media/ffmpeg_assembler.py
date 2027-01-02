import hashlib
import shutil
import subprocess
import tempfile
from pathlib import Path

from app.adapters.media._subprocess import MediaSubprocessTimeout, run_media_subprocess
from app.adapters.media.ffprobe import FfprobeMediaProbe
from app.ports.media_assembly import (
    MediaAssembler,
    MediaAssemblyError,
    MediaAssemblyRequest,
    MediaAssemblyResult,
    TimedAudioTrack,
)
from app.ports.media_intake import (
    DownloadedMedia,
    MediaProbe,
    MediaProbeError,
    MediaProbeResult,
)

_ALLOWED_SUBTITLE_SUFFIXES: frozenset[str] = frozenset({".srt", ".ass", ".ssa", ".vtt"})
DEFAULT_SUBTITLE_FONT_NAME = "Noto Sans CJK SC"
_UNSAFE_FONT_NAME_CHARS: frozenset[str] = frozenset("':,;\\\n\r=")
_MAX_OUTPUT_WIDTH = 4096
_MAX_OUTPUT_HEIGHT = 4096
_MAX_OUTPUT_FPS = 120
_XFADE_NAME_MAP: dict[str, str] = {
    "fade": "fade",
    "dissolve": "dissolve",
    "wipe_left": "wipeleft",
    "slide_left": "slideleft",
}


class SubtitleFontMissingError(MediaAssemblyError):
    """Raised when the required Chinese subtitle font is unavailable via fontconfig."""


def verify_subtitle_font_for_locale_sync(
    locale: str = "zh-CN",
    font_name: str | None = None,
    *,
    fc_list_path: str = "fc-list",
    timeout_seconds: float = 5.0,
) -> str:
    """Assert that a font covering `locale` is installed via fontconfig `fc-list :lang=<tag>`."""
    from app.domain.video.locales import LocaleNotSupportedError, subtitle_font_spec_for_locale

    try:
        spec_font, lang_tag = subtitle_font_spec_for_locale(locale)
    except LocaleNotSupportedError as exc:
        err = SubtitleFontMissingError(str(exc))
        err.code = "LOCALE_NOT_SUPPORTED"
        raise err from exc

    cleaned = (font_name or spec_font).strip()
    if not cleaned or any(ch in _UNSAFE_FONT_NAME_CHARS for ch in cleaned):
        raise MediaAssemblyError(f"Invalid subtitle font name: {font_name!r}")
    try:
        proc = subprocess.run(
            [fc_list_path, f":lang={lang_tag}", "family"],
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
    except FileNotFoundError as exc:
        raise SubtitleFontMissingError(
            f"fontconfig tool 'fc-list' is not installed; cannot verify subtitle font for {locale}."
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise SubtitleFontMissingError(
            f"Timed out while verifying subtitle fonts for {locale} via fc-list."
        ) from exc
    if proc.returncode != 0:
        raise SubtitleFontMissingError(
            f"fc-list exited with status {proc.returncode}; cannot verify subtitle font for {locale}."
        )
    raw_output = proc.stdout.strip()
    if not raw_output:
        raise SubtitleFontMissingError(
            f"No fonts found via 'fc-list :lang={lang_tag}' for locale {locale}."
        )
    families: set[str] = set()
    for line in raw_output.splitlines():
        for part in line.split(","):
            item = part.strip().lower()
            if item:
                families.add(item)
    if cleaned.lower() not in families:
        raise SubtitleFontMissingError(
            f"Required subtitle font '{cleaned}' not found via fc-list :lang={lang_tag}."
        )
    return cleaned


def verify_chinese_subtitle_font_sync(
    font_name: str = DEFAULT_SUBTITLE_FONT_NAME,
    *,
    fc_list_path: str = "fc-list",
    timeout_seconds: float = 5.0,
) -> str:
    """Assert that `font_name` is installed and covers Chinese glyphs via `fc-list :lang=zh`."""
    return verify_subtitle_font_for_locale_sync(
        "zh-CN",
        font_name,
        fc_list_path=fc_list_path,
        timeout_seconds=timeout_seconds,
    )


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
        subtitle_font_name: str = DEFAULT_SUBTITLE_FONT_NAME,
        fc_list_path: str = "fc-list",
    ) -> None:
        self.ffmpeg_path = ffmpeg_path
        self.probe = probe or FfprobeMediaProbe()
        self.timeout_seconds = timeout_seconds
        self.filter_check_timeout_seconds = filter_check_timeout_seconds
        self.subtitle_font_name = subtitle_font_name.strip()
        self.fc_list_path = fc_list_path
        self._filters: str | None = None
        self._verified_subtitle_fonts: dict[str, str] = {}

    async def _ensure_subtitle_font(self, locale: str = "zh-CN") -> str:
        from app.domain.video.locales import normalize_locale_bcp47

        norm_locale = normalize_locale_bcp47(locale)
        cached = self._verified_subtitle_fonts.get(norm_locale)
        if cached is not None:
            return cached
        import asyncio

        verified = await asyncio.to_thread(
            verify_subtitle_font_for_locale_sync,
            norm_locale,
            self.subtitle_font_name,
            fc_list_path=self.fc_list_path,
            timeout_seconds=self.filter_check_timeout_seconds,
        )
        self._verified_subtitle_fonts[norm_locale] = verified
        return verified

    async def compose(self, request: MediaAssemblyRequest) -> MediaAssemblyResult:
        self._validate(request)
        if request.subtitles_path is not None:
            # Fail closed before normalizing or writing any output file if required font is missing.
            await self._ensure_subtitle_font(request.subtitle_locale)
        output_path = _assert_safe_path(request.output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        work_dir = Path(tempfile.mkdtemp(prefix=".compose-", dir=output_path.parent))
        try:
            normalized = await self._normalize_clips(request, work_dir)
            silent = work_dir / "silent.mp4"
            if self._has_active_transitions(request):
                await self._concat_with_transitions(request, normalized, silent)
            else:
                await self._concat(normalized, work_dir / "concat.txt", silent)
            preserved_tracks = await self._extract_preserved_clip_audio(request, work_dir)
            merged_voiceover = await self._prepare_voiceover(
                request,
                work_dir,
                extra_tracks=preserved_tracks,
            )
            await self._add_audio_and_subtitles(
                request,
                silent,
                work_dir,
                output_path,
                voiceover_path=merged_voiceover,
            )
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
        if request.clip_durations and len(request.clip_durations) != len(request.clips):
            raise MediaAssemblyError("clip_durations length must match clips length.")
        for duration in request.clip_durations:
            if duration <= 0:
                raise MediaAssemblyError("clip_durations entries must be positive.")
        if request.transitions and len(request.transitions) != max(0, len(request.clips) - 1):
            raise MediaAssemblyError(
                "transitions length must equal len(clips) - 1."
            )
        for spec in request.transitions:
            if spec.transition_type != "none" and spec.transition_type not in _XFADE_NAME_MAP:
                raise MediaAssemblyError(
                    f"Unsupported transition type: {spec.transition_type}"
                )
            if spec.transition_type != "none" and spec.duration_seconds <= 0:
                raise MediaAssemblyError(
                    "Active transition duration_seconds must be positive."
                )
        for track in request.shot_audio_tracks:
            if not track.path.is_file():
                raise MediaAssemblyError(f"Audio track does not exist: {track.path.name}")
            if track.start_seconds < 0:
                raise MediaAssemblyError("Audio track start_seconds must be non-negative.")
            _assert_safe_path(track.path)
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

    @staticmethod
    def _has_active_transitions(request: MediaAssemblyRequest) -> bool:
        return len(request.clips) > 1 and any(
            spec.transition_type in _XFADE_NAME_MAP and spec.duration_seconds > 0
            for spec in request.transitions
        )

    async def _probe_media(
        self, path: Path, mime_type: str = "video/mp4"
    ) -> MediaProbeResult | None:
        try:
            return await self.probe.probe(
                DownloadedMedia(path=path, sha256="", size_bytes=0, mime_type=mime_type)
            )
        except MediaProbeError:
            return None

    async def _probe_duration(self, path: Path, mime_type: str = "video/mp4") -> float | None:
        media = await self._probe_media(path, mime_type=mime_type)
        return media.duration_seconds if media is not None else None

    async def _normalize_clips(self, request: MediaAssemblyRequest, work_dir: Path) -> list[Path]:
        from app.domain.video.aspect_ratio import build_video_fit_filter, resolve_clip_fit_mode

        need_probe = request.fit_mode == "pad" or bool(request.clip_durations)
        normalized: list[Path] = []
        for index, clip in enumerate(request.clips):
            target = work_dir / f"clip-{index}.mp4"
            probed = await self._probe_media(clip) if need_probe else None
            effective_fit_mode = resolve_clip_fit_mode(
                requested_fit_mode=request.fit_mode,
                source_width=probed.width if probed is not None else None,
                source_height=probed.height if probed is not None else None,
                target_width=request.width,
                target_height=request.height,
            )
            scale = build_video_fit_filter(
                width=request.width,
                height=request.height,
                fit_mode=effective_fit_mode,
                crop_anchor=request.crop_anchor,
            )
            vf_parts = [scale, f"fps={request.fps}", "settb=AVTB", "setpts=PTS-STARTPTS"]
            duration_args: list[str] = []
            if request.clip_durations:
                target_duration = float(request.clip_durations[index])
                source_duration = probed.duration_seconds if probed is not None else None
                if source_duration is not None and source_duration < target_duration:
                    pad_seconds = max(0.05, target_duration - source_duration + 0.1)
                    vf_parts.append(
                        f"tpad=stop_mode=clone:stop_duration={pad_seconds:.3f}"
                    )
                duration_args = ["-t", f"{target_duration:.3f}"]
            # Always pass -an to strip native clip audio (coordinator approval B2 item (7)).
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
                    ",".join(vf_parts),
                    "-r",
                    str(request.fps),
                    "-video_track_timescale",
                    "90000",
                    *duration_args,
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
                "-an",
                "--",
                str(output_path),
            ]
        )

    async def _concat_with_transitions(
        self,
        request: MediaAssemblyRequest,
        clips: list[Path],
        output_path: Path,
    ) -> None:
        durations: list[float] = []
        for clip in clips:
            probed = await self._probe_duration(clip)
            if probed is None or probed <= 0:
                raise MediaAssemblyError("Could not determine clip duration for transition.")
            durations.append(probed)

        args = ["-y", "-loglevel", "error"]
        for clip in clips:
            args.extend(["-protocol_whitelist", "file", "-i", str(_assert_safe_path(clip))])

        filter_parts: list[str] = []
        # Normalize all inputs to a shared timebase (1/90000) AFTER fps so mixing
        # hard-cut concat segments with xfade transitions never triggers a timebase mismatch.
        for idx in range(len(clips)):
            filter_parts.append(f"[{idx}:v]fps={request.fps},settb=1/90000[vin{idx}]")
        current_label = "[vin0]"
        current_duration = durations[0]
        for idx in range(len(clips) - 1):
            spec = request.transitions[idx]
            next_label = f"[vin{idx + 1}]"
            out_label = f"[vxf{idx}]"
            next_dur = durations[idx + 1]
            if spec.transition_type == "none" or spec.duration_seconds <= 0:
                # Hard cut implemented via zero-overlap concat filter segment.
                filter_parts.append(
                    f"{current_label}{next_label}concat=n=2:v=1:a=0,settb=1/90000{out_label}"
                )
                current_duration = current_duration + next_dur
            else:
                ff_name = _XFADE_NAME_MAP[spec.transition_type]
                overlap = min(
                    float(spec.duration_seconds),
                    max(0.05, min(current_duration, next_dur) - 0.05),
                )
                offset = max(0.0, current_duration - overlap)
                filter_parts.append(
                    f"{current_label}{next_label}"
                    f"xfade=transition={ff_name}:duration={overlap:.3f}:offset={offset:.3f},"
                    f"settb=1/90000{out_label}"
                )
                current_duration = current_duration + next_dur - overlap
            current_label = out_label

        args.extend(
            [
                "-filter_complex",
                ";".join(filter_parts),
                "-map",
                current_label,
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
                str(output_path),
            ]
        )
        await self._run(args)

    async def _extract_preserved_clip_audio(
        self,
        request: MediaAssemblyRequest,
        work_dir: Path,
    ) -> list[TimedAudioTrack]:
        """Extract audio streams from avatar/lip-sync clips listed in preserve_clip_audio_indices."""
        if not request.preserve_clip_audio_indices:
            return []
        preserved = set(request.preserve_clip_audio_indices)
        tracks: list[TimedAudioTrack] = []
        cursor = 0.0
        for idx, clip in enumerate(request.clips):
            dur: float | None = None
            if request.clip_durations:
                dur = float(request.clip_durations[idx])
            else:
                dur = await self._probe_duration(clip)
            if idx in preserved:
                probe_info = None
                try:
                    probe_info = await self.probe.probe(
                        DownloadedMedia(
                            path=clip,
                            sha256="",
                            size_bytes=0,
                            mime_type="video/mp4",
                        )
                    )
                except MediaProbeError:
                    probe_info = None
                if probe_info is not None and probe_info.has_audio:
                    wav_out = work_dir / f"preserved-audio-{idx}.wav"
                    cmd = [
                        "-y",
                        "-loglevel",
                        "error",
                        "-protocol_whitelist",
                        "file",
                        "-i",
                        str(_assert_safe_path(clip)),
                        "-vn",
                        "-ar",
                        "48000",
                        "-ac",
                        "2",
                    ]
                    if dur is not None and dur > 0:
                        cmd.extend(["-t", f"{dur:.3f}"])
                    cmd.extend(["-c:a", "pcm_s16le", "--", str(wav_out)])
                    await self._run(cmd)
                    tracks.append(
                        TimedAudioTrack(
                            path=wav_out,
                            start_seconds=round(cursor, 3),
                            duration_seconds=dur,
                            volume=1.0,
                        )
                    )
            step_dur = dur if dur is not None and dur > 0 else 0.0
            overlap = 0.0
            if idx < len(request.transitions) and request.transitions[idx].transition_type != "none":
                overlap = float(request.transitions[idx].duration_seconds)
            cursor += max(0.0, step_dur - overlap)
        return tracks

    async def _prepare_voiceover(
        self,
        request: MediaAssemblyRequest,
        work_dir: Path,
        *,
        extra_tracks: list[TimedAudioTrack] | None = None,
    ) -> Path | None:
        all_tracks = [*request.shot_audio_tracks, *(extra_tracks or [])]
        if not all_tracks:
            return request.voiceover_path
        merged_path = work_dir / "merged-voiceover.wav"
        args = ["-y", "-loglevel", "error"]
        filter_parts: list[str] = []
        labels: list[str] = []
        for index, track in enumerate(all_tracks):
            args.extend(
                ["-protocol_whitelist", "file", "-i", str(_assert_safe_path(track.path))]
            )
            delay_ms = max(0, round(track.start_seconds * 1000))
            chain = f"[{index}:a]aformat=sample_rates=48000:channel_layouts=stereo"
            if track.duration_seconds is not None and track.duration_seconds > 0:
                chain += f",atrim=0:{track.duration_seconds:.3f},asetpts=PTS-STARTPTS"
            if abs(track.volume - 1.0) > 1e-3:
                chain += f",volume={track.volume:.3f}"
            if delay_ms > 0:
                chain += f",adelay={delay_ms}|{delay_ms}"
            label = f"[vo{index}]"
            filter_parts.append(f"{chain}{label}")
            labels.append(label)

        if len(labels) == 1:
            final_chain = f"{filter_parts[0]};{labels[0]}anull[voout]"
        else:
            final_chain = (
                ";".join(filter_parts)
                + ";"
                + "".join(labels)
                + f"amix=inputs={len(labels)}:duration=longest:normalize=0[voout]"
            )
        args.extend(
            [
                "-filter_complex",
                final_chain,
                "-map",
                "[voout]",
                "-ar",
                "48000",
                "-ac",
                "2",
                "-c:a",
                "pcm_s16le",
                "--",
                str(merged_path),
            ]
        )
        await self._run(args)
        return merged_path

    async def _add_audio_and_subtitles(
        self,
        request: MediaAssemblyRequest,
        silent_path: Path,
        work_dir: Path,
        output_path: Path,
        *,
        voiceover_path: Path | None,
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
        vo_index: int | None = None
        music_index: int | None = None
        if voiceover_path is not None:
            args.extend(
                [
                    "-protocol_whitelist",
                    "file",
                    "-i",
                    str(_assert_safe_path(voiceover_path)),
                ]
            )
            vo_index = input_index
            input_index += 1
        if request.music_path is not None:
            args.extend(
                [
                    "-stream_loop",
                    "-1",
                    "-protocol_whitelist",
                    "file",
                    "-i",
                    str(_assert_safe_path(request.music_path)),
                ]
            )
            music_index = input_index
            input_index += 1

        video_filters: list[str] = []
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
            from app.domain.video.aspect_ratio import build_subtitle_force_style

            font_name = await self._ensure_subtitle_font(request.subtitle_locale)
            subtitle_name = f"subs{suffix}"
            shutil.copyfile(request.subtitles_path, work_dir / subtitle_name)
            if suffix in {".ass", ".ssa"}:
                # Preserve ASS/SSA embedded PlayRes, margins, outlines, and inline colour tags.
                video_filters.append(f"subtitles=filename={subtitle_name}")
            else:
                force_style = build_subtitle_force_style(
                    font_name=font_name,
                    width=request.width,
                    height=request.height,
                )
                video_filters.append(
                    f"subtitles=filename={subtitle_name}:force_style='{force_style}'"
                )

        if request.ai_disclosure_badge_text:
            badge_text = request.ai_disclosure_badge_text.strip()
            if badge_text:
                if not await self._supports_filter("drawtext"):
                    raise MediaAssemblyError(
                        "This ffmpeg build does not include the drawtext filter required for AI disclosure badge."
                    )
                font_name = await self._ensure_subtitle_font(request.subtitle_locale)
                badge_file = work_dir / "ai_badge.txt"
                badge_file.write_text(badge_text, encoding="utf-8")
                safe_font = font_name.replace("'", "")
                video_filters.append(
                    f"drawtext=textfile=ai_badge.txt:font='{safe_font}':"
                    "fontsize=20:fontcolor=white:box=1:boxcolor=black@0.55:"
                    "boxborderw=8:x=w-tw-16:y=16"
                )
        video_filter = ",".join(video_filters)

        if vo_index is not None or music_index is not None:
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
            if probe.duration_seconds is None or probe.duration_seconds <= 0:
                raise MediaAssemblyError("The concatenated video has no readable duration.")
            dur = probe.duration_seconds
            fade_in = max(0.0, min(request.music_fade_in_seconds, dur / 2))
            fade_out = max(0.0, min(request.music_fade_out_seconds, dur / 2))
            fade_out_start = max(0.0, dur - fade_out)

            if vo_index is not None and music_index is not None:
                music_chain = (
                    f"[{music_index}:a]"
                    f"aformat=sample_rates=48000:channel_layouts=stereo,"
                    f"volume={request.music_volume},"
                    f"atrim=0:{dur:.3f},asetpts=PTS-STARTPTS"
                )
                if fade_in > 0:
                    music_chain += f",afade=t=in:st=0:d={fade_in:.3f}"
                if fade_out > 0:
                    music_chain += f",afade=t=out:st={fade_out_start:.3f}:d={fade_out:.3f}"
                music_chain += "[music_pre]"

                vo_chain = (
                    f"[{vo_index}:a]"
                    f"aformat=sample_rates=48000:channel_layouts=stereo,"
                    f"volume={request.voiceover_volume},"
                    f"apad=whole_dur={dur:.3f},atrim=0:{dur:.3f},asetpts=PTS-STARTPTS"
                )
                if request.enable_music_ducking:
                    chain = (
                        f"{music_chain};"
                        f"{vo_chain},asplit=2[vo_main][vo_sc];"
                        "[music_pre][vo_sc]sidechaincompress="
                        "threshold=0.02:ratio=6:attack=20:release=300[music_ducked];"
                        "[vo_main][music_ducked]amix=inputs=2:duration=first:normalize=0,"
                        "alimiter=limit=0.95[aout]"
                    )
                else:
                    chain = (
                        f"{music_chain};{vo_chain}[vo_main];"
                        "[vo_main][music_pre]amix=inputs=2:duration=first:normalize=0,"
                        "alimiter=limit=0.95[aout]"
                    )
            elif vo_index is not None:
                chain = (
                    f"[{vo_index}:a]"
                    f"aformat=sample_rates=48000:channel_layouts=stereo,"
                    f"volume={request.voiceover_volume},"
                    f"apad=whole_dur={dur:.3f},atrim=0:{dur:.3f},asetpts=PTS-STARTPTS,"
                    "alimiter=limit=0.95[aout]"
                )
            else:
                assert music_index is not None
                music_chain = (
                    f"[{music_index}:a]"
                    f"aformat=sample_rates=48000:channel_layouts=stereo,"
                    f"volume={request.music_volume},"
                    f"atrim=0:{dur:.3f},asetpts=PTS-STARTPTS"
                )
                if fade_in > 0:
                    music_chain += f",afade=t=in:st=0:d={fade_in:.3f}"
                if fade_out > 0:
                    music_chain += f",afade=t=out:st={fade_out_start:.3f}:d={fade_out:.3f}"
                chain = f"{music_chain},alimiter=limit=0.95[aout]"

            args.extend(["-filter_complex", chain, "-map", "0:v", "-map", "[aout]"])
            args.extend(
                [
                    "-c:a",
                    "aac",
                    "-b:a",
                    "192k",
                    "-t",
                    f"{dur:.3f}",
                ]
            )
        else:
            args.extend(["-map", "0:v", "-an"])

        if video_filter:
            args.extend(["-vf", video_filter])
            args.extend(["-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p"])
        else:
            args.extend(["-c:v", "copy"])
        if request.ai_disclosure_metadata:
            for meta_key, meta_val in sorted(request.ai_disclosure_metadata.items()):
                clean_key = str(meta_key).strip()
                if clean_key and all(ch.isalnum() or ch in "_-" for ch in clean_key):
                    args.extend(["-metadata", f"{clean_key}={meta_val}"])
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
