from pathlib import Path
from typing import Protocol


class MediaContactSheetError(Exception):
    code = "MEDIA_CONTACT_SHEET_ERROR"


class MediaContactSheet(Protocol):
    async def create(self, video: Path, output_path: Path) -> Path: ...
