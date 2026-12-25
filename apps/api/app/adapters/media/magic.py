from typing import Literal

MAX_UPLOAD_VIDEO_WIDTH = 4096
MAX_UPLOAD_VIDEO_HEIGHT = 4096
MAX_UPLOAD_VIDEO_FPS = 120.0

_CONTAINER_BY_SUFFIX: dict[str, Literal["isobmff", "ebml"]] = {
    ".mp4": "isobmff",
    ".mov": "isobmff",
    ".m4v": "isobmff",
    ".webm": "ebml",
}


def sniff_video_container(header: bytes) -> Literal["isobmff", "ebml"] | None:
    if len(header) >= 4 and header[:4] == b"\x1a\x45\xdf\xa3":
        return "ebml"
    if len(header) >= 8 and header[4:8] == b"ftyp":
        box_size = int.from_bytes(header[:4], byteorder="big")
        if box_size == 0 or box_size == 1 or box_size >= 8:
            return "isobmff"
    return None


def validate_video_magic(suffix: str, header: bytes) -> None:
    expected = _CONTAINER_BY_SUFFIX.get(suffix.lower())
    if expected is None:
        raise ValueError(f"Unsupported video suffix: {suffix}")
    detected = sniff_video_container(header)
    if detected != expected:
        raise ValueError(
            "Uploaded file content does not match the declared video container format."
        )


def validate_video_dimensions(
    *,
    width: int | None,
    height: int | None,
    fps: float | None = None,
) -> None:
    if width is not None and (width < 1 or width > MAX_UPLOAD_VIDEO_WIDTH):
        raise ValueError(
            f"Video width exceeds the allowed limit of {MAX_UPLOAD_VIDEO_WIDTH}px."
        )
    if height is not None and (height < 1 or height > MAX_UPLOAD_VIDEO_HEIGHT):
        raise ValueError(
            f"Video height exceeds the allowed limit of {MAX_UPLOAD_VIDEO_HEIGHT}px."
        )
    if fps is not None and (fps <= 0 or fps > MAX_UPLOAD_VIDEO_FPS):
        raise ValueError(
            f"Video frame rate exceeds the allowed limit of {MAX_UPLOAD_VIDEO_FPS} fps."
        )
