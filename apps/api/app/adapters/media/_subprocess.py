import asyncio
from pathlib import Path

_MAX_CAPTURED_BYTES = 2 * 1024 * 1024


class MediaSubprocessTimeout(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)


async def run_media_subprocess(
    executable: str,
    args: list[str],
    *,
    timeout_seconds: float,
    cwd: Path | None = None,
) -> tuple[int, bytes, bytes]:
    process = await asyncio.create_subprocess_exec(
        executable,
        *args,
        cwd=str(cwd) if cwd is not None else None,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(
            process.communicate(),
            timeout=timeout_seconds,
        )
    except TimeoutError as exc:
        await _kill_and_reap(process)
        raise MediaSubprocessTimeout(
            f"{executable} exceeded timeout of {timeout_seconds}s."
        ) from exc
    except BaseException:
        await _kill_and_reap(process)
        raise
    return (
        process.returncode if process.returncode is not None else -1,
        stdout[:_MAX_CAPTURED_BYTES],
        stderr[-_MAX_CAPTURED_BYTES:],
    )


async def _kill_and_reap(process: asyncio.subprocess.Process) -> None:
    if process.returncode is not None:
        return
    try:
        process.kill()
    except ProcessLookupError:
        pass
    await process.wait()
