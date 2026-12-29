"""Global operational paid-call kill switch (REM_PAID_CALLS_ENABLED, M3-5 / D3=A).

Independent from:
- Project-level hard caps (M1-3 `max_*=0` enforcement)
- Commercial live-charge lock (`REM_STORE_WORKFLOW_LIVE_CHARGE_ENABLED`, M3-1)

Resolution rules:
1. Env baseline `settings.paid_calls_enabled` (default True). If False -> BLOCK.
2. Redis runtime override key `settings.paid_calls_redis_key` (`rem:ops:paid_calls_enabled`).
   If set to a falsy token -> BLOCK without restarting containers.
3. If Redis is unreachable or times out (0.2s budget), emit a structured warning
   and fall back to `settings.paid_calls_enabled` so transient Redis blips do not
   falsely stop healthy workflows.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from typing import Literal

import redis as redis_client

from app.observability.metrics import METRICS_REGISTRY
from app.settings import settings

LOGGER = logging.getLogger(__name__)

PAID_CALLS_DISABLED_CODE = "PAID_CALLS_DISABLED"
_FALSY_TOKENS: frozenset[str] = frozenset({"0", "false", "off", "no", "disabled"})
_TRUTHY_TOKENS: frozenset[str] = frozenset({"1", "true", "on", "yes", "enabled"})

PaidOperation = Literal[
    "text",
    "image",
    "video",
    "tts",
    "avatar_video",
    "lip_sync",
    "dubbing_tts",
    "translation",
]


def _read_redis_override_sync() -> str | None:
    client = redis_client.Redis.from_url(
        settings.redis_url,
        socket_connect_timeout=0.2,
        socket_timeout=0.2,
        decode_responses=True,
    )
    try:
        raw = client.get(settings.paid_calls_redis_key)
    finally:
        client.close()
    if raw is None:
        return None
    return str(raw).strip().lower()


def _write_redis_override_sync(value: str | None) -> None:
    client = redis_client.Redis.from_url(
        settings.redis_url,
        socket_connect_timeout=2.0,
        socket_timeout=2.0,
        decode_responses=True,
    )
    try:
        if value is None:
            client.delete(settings.paid_calls_redis_key)
        else:
            client.set(settings.paid_calls_redis_key, value)
    finally:
        client.close()


async def is_paid_calls_enabled() -> tuple[bool, str]:
    """Return (enabled, reason_source)."""
    if not settings.paid_calls_enabled:
        METRICS_REGISTRY.set_paid_calls_enabled(False)
        return False, "env"

    try:
        override = await asyncio.to_thread(_read_redis_override_sync)
    except (redis_client.RedisError, OSError, TimeoutError) as exc:
        LOGGER.warning(
            "failed to read paid-calls Redis override; falling back to env baseline",
            extra={
                "event": "paid_calls_redis_check_failed",
                "error_type": type(exc).__name__,
            },
        )
        METRICS_REGISTRY.set_paid_calls_enabled(True)
        return True, "env_fallback"

    if override in _FALSY_TOKENS:
        METRICS_REGISTRY.set_paid_calls_enabled(False)
        return False, "redis_override"
    if override in _TRUTHY_TOKENS or override is None:
        METRICS_REGISTRY.set_paid_calls_enabled(True)
        return True, "redis_override" if override is not None else "env"

    # Unknown override value fails closed to protect spend.
    METRICS_REGISTRY.set_paid_calls_enabled(False)
    return False, "redis_override_invalid"


async def ensure_paid_calls_enabled(operation: PaidOperation) -> None:
    """Block new paid provider calls when the global kill switch is active."""
    enabled, source = await is_paid_calls_enabled()
    if enabled:
        return
    METRICS_REGISTRY.inc_paid_calls_blocked(operation)
    LOGGER.warning(
        "paid provider submission blocked by global kill switch",
        extra={
            "event": "paid_calls_blocked",
            "operation": operation,
            "source": source,
            "error_code": PAID_CALLS_DISABLED_CODE,
        },
    )
    from app.application.video_projects import StepBlocked

    raise StepBlocked(
        PAID_CALLS_DISABLED_CODE,
        "Paid external provider calls are temporarily disabled by the global kill switch.",
    )


def _cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Manage the global REM_PAID_CALLS_ENABLED Redis runtime override."
    )
    parser.add_argument(
        "action",
        choices=("status", "disable", "enable", "clear"),
        help="Inspect or toggle the runtime kill switch override.",
    )
    args = parser.parse_args(argv)
    if args.action == "disable":
        _write_redis_override_sync("false")
    elif args.action == "enable":
        _write_redis_override_sync("true")
    elif args.action == "clear":
        _write_redis_override_sync(None)
    enabled, source = asyncio.run(is_paid_calls_enabled())
    print(f"paid_calls_enabled={str(enabled).lower()} source={source}")
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli(sys.argv[1:]))
