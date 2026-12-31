import asyncio
import shutil
import subprocess
from pathlib import Path

import pytest

from app.adapters.media.ffprobe import FfprobeMediaProbe
from app.ports.media_intake import DownloadedMedia, MediaProbeError, MediaProbeUnavailable


def _media(path: Path) -> DownloadedMedia:
    return DownloadedMedia(
        path=path,
        sha256="a" * 64,
        size_bytes=path.stat().st_size if path.exists() else 0,
        mime_type="video/mp4",
    )


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg and ffprobe are required for the real media probe test",
)
def test_ffprobe_reads_a_real_mp4(tmp_path: Path) -> None:
    path = tmp_path / "clip.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=320x240:d=1",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=44100:cl=stereo",
            "-shortest",
            "-c:v",
            "mpeg4",
            "-c:a",
            "aac",
            "-t",
            "1",
            str(path),
        ],
        check=True,
        capture_output=True,
    )

    result = asyncio.run(FfprobeMediaProbe().probe(_media(path)))

    assert result.width == 320
    assert result.height == 240
    assert result.video_codec is not None
    assert result.has_audio is True
    assert result.duration_seconds == pytest.approx(1.0, abs=0.2)

    # Verify -protocol_whitelist file blocks HLS playlists pointing to HTTP.
    playlist = tmp_path / "evil.m3u8"
    playlist.write_text(
        "#EXTM3U\n#EXT-X-VERSION:3\n#EXTINF:10.0,\nhttp://127.0.0.1:9999/secret.ts\n",
        encoding="utf-8",
    )
    with pytest.raises(MediaProbeError):
        asyncio.run(FfprobeMediaProbe().probe(_media(playlist)))


async def test_missing_ffprobe_is_reported(tmp_path: Path) -> None:
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"not-a-video")

    with pytest.raises(MediaProbeUnavailable):
        await FfprobeMediaProbe("/definitely/missing/ffprobe").probe(_media(path))


async def test_probe_audio_accepts_audio_only_and_probe_rejects_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    from app.adapters.media import ffprobe as ffprobe_mod

    audio_path = tmp_path / "voiceover.mp3"
    audio_path.write_bytes(b"fake-mp3-bytes")
    audio_payload = {
        "streams": [
            {"codec_type": "audio", "codec_name": "mp3", "duration": "2.45"},
        ],
        "format": {"duration": "2.50"},
    }

    async def _fake_exec(*_args: object, **_kwargs: object) -> tuple[int, bytes, bytes]:
        return 0, json.dumps(audio_payload).encode("utf-8"), b""

    monkeypatch.setattr(ffprobe_mod, "run_media_subprocess", _fake_exec)
    probe = FfprobeMediaProbe()
    media = DownloadedMedia(
        path=audio_path,
        sha256="b" * 64,
        size_bytes=audio_path.stat().st_size,
        mime_type="audio/mpeg",
    )

    audio_result = await probe.probe_audio(media)
    assert audio_result.duration_seconds == pytest.approx(2.45, abs=0.01)
    assert audio_result.width is None
    assert audio_result.height is None
    assert audio_result.video_codec is None
    assert audio_result.has_audio is True

    # Video probe must remain strict and reject audio-only files.
    with pytest.raises(MediaProbeError, match="no video stream"):
        await probe.probe(media)


async def test_probe_audio_rejects_file_without_audio_stream(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    from app.adapters.media import ffprobe as ffprobe_mod

    video_only = tmp_path / "silent.mp4"
    video_only.write_bytes(b"fake-mp4")
    payload = {
        "streams": [{"codec_type": "video", "codec_name": "h264", "width": 720, "height": 1280}],
        "format": {"duration": "3.0"},
    }

    async def _fake_exec(*_args: object, **_kwargs: object) -> tuple[int, bytes, bytes]:
        return 0, json.dumps(payload).encode("utf-8"), b""

    monkeypatch.setattr(ffprobe_mod, "run_media_subprocess", _fake_exec)
    with pytest.raises(MediaProbeError, match="no audio stream"):
        await FfprobeMediaProbe().probe_audio(_media(video_only))


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg and ffprobe are required for real audio probe test",
)
def test_ffprobe_probe_audio_reads_real_mp3_and_probe_rejects_it(tmp_path: Path) -> None:
    audio_path = tmp_path / "voiceover.mp3"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1.2",
            "-c:a",
            "libmp3lame",
            str(audio_path),
        ],
        check=True,
        capture_output=True,
    )
    media = DownloadedMedia(
        path=audio_path,
        sha256="c" * 64,
        size_bytes=audio_path.stat().st_size,
        mime_type="audio/mpeg",
    )
    probe = FfprobeMediaProbe()
    res = asyncio.run(probe.probe_audio(media))
    assert res.has_audio is True
    assert res.video_codec is None
    assert res.width is None
    assert res.height is None
    assert res.duration_seconds == pytest.approx(1.2, abs=0.25)

    with pytest.raises(MediaProbeError, match="no video stream"):
        asyncio.run(probe.probe(media))
