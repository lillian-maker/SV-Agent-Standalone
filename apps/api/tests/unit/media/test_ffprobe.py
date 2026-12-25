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
