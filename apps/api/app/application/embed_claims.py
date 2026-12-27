"""One-time, zero-credential `matter_ref` embed claim service (DEC-M2-08).

Controlled HTTPS embedding supports strictly 3 heavy-interaction media sub-workbenches:
- ``review``: 成片审片、字幕轨与 13 项质检定位
- ``timeline-diff``: 分镜时间轴与版本对比
- ``media-upload``: 大文件素材上传与裁剪

Tokens never appear in embed URLs. A host mints an opaque ``mr_*`` claim via
``POST /api/desktop/v1/embed/claims`` and opens ``/embed/<subworkbench>?matter_ref=mr_*``.
The embedded document receives its Bearer token over allowlisted ``postMessage`` (in memory
only) and atomically consumes the claim once via
``POST /api/desktop/v1/embed/claims/{matter_ref}/resolve``.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol
from uuid import UUID

from redis.asyncio import Redis

from app.domain.video.context_pointers import (
    EcosystemContextPointers,
    validate_context_pointers,
)

EmbedSubworkbench = Literal["review", "timeline-diff", "media-upload", "assets"]

ALLOWED_EMBED_SUBWORKBENCHES: frozenset[str] = frozenset(
    {"review", "timeline-diff", "media-upload", "assets"}
)

DEFAULT_CLAIM_TTL_SECONDS = 120
MIN_CLAIM_TTL_SECONDS = 30
MAX_CLAIM_TTL_SECONDS = 300
_KEY_PREFIX = "rem:embed-claim:"
_CONSUMED_PREFIX = "rem:embed-claim-consumed:"


class EmbedClaimError(Exception):
    def __init__(self, status: int, code: str, title: str, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.code = code
        self.title = title
        self.detail = detail


@dataclass(frozen=True, slots=True)
class EmbedClaim:
    matter_ref: str
    subworkbench: EmbedSubworkbench
    tenant_id: UUID
    user_id: str
    project_id: UUID | None
    script_id: UUID | None
    control_version_id: UUID | None
    variant_version_id: UUID | None
    expires_at: datetime
    context_pointers: dict[str, str | None] | None = None

    def to_json(self) -> str:
        return json.dumps(
            {
                "matter_ref": self.matter_ref,
                "subworkbench": self.subworkbench,
                "tenant_id": str(self.tenant_id),
                "user_id": self.user_id,
                "project_id": str(self.project_id) if self.project_id else None,
                "script_id": str(self.script_id) if self.script_id else None,
                "control_version_id": (
                    str(self.control_version_id) if self.control_version_id else None
                ),
                "variant_version_id": (
                    str(self.variant_version_id) if self.variant_version_id else None
                ),
                "expires_at": self.expires_at.isoformat(),
                "context_pointers": self.context_pointers,
            }
        )

    @classmethod
    def from_json(cls, raw: str) -> EmbedClaim:
        data = json.loads(raw)
        sub = str(data["subworkbench"])
        if sub not in ALLOWED_EMBED_SUBWORKBENCHES:
            raise ValueError("Invalid subworkbench in stored claim")
        raw_ctx = data.get("context_pointers")
        ctx_dict = dict(raw_ctx) if isinstance(raw_ctx, dict) else None
        return cls(
            matter_ref=str(data["matter_ref"]),
            subworkbench=sub,  # type: ignore[arg-type]
            tenant_id=UUID(str(data["tenant_id"])),
            user_id=str(data["user_id"]),
            project_id=UUID(str(data["project_id"])) if data.get("project_id") else None,
            script_id=UUID(str(data["script_id"])) if data.get("script_id") else None,
            control_version_id=(
                UUID(str(data["control_version_id"]))
                if data.get("control_version_id")
                else None
            ),
            variant_version_id=(
                UUID(str(data["variant_version_id"]))
                if data.get("variant_version_id")
                else None
            ),
            expires_at=datetime.fromisoformat(str(data["expires_at"])),
            context_pointers=ctx_dict,
        )


def _digest_ref(matter_ref: str) -> str:
    return hashlib.sha256(matter_ref.encode("utf-8")).hexdigest()


class EmbedClaimStore(Protocol):
    async def save(self, claim: EmbedClaim, ttl_seconds: int) -> None: ...
    async def get(self, matter_ref: str) -> EmbedClaim | None: ...
    async def consume(
        self,
        matter_ref: str,
        *,
        tenant_id: UUID,
        user_id: str,
    ) -> EmbedClaim | None: ...
    async def was_consumed_by(
        self,
        matter_ref: str,
        *,
        tenant_id: UUID,
        user_id: str,
    ) -> bool: ...


class InMemoryEmbedClaimStore:
    """In-memory single-use TTL store used in unit tests and fallback."""

    def __init__(self) -> None:
        self._claims: dict[str, tuple[float, EmbedClaim]] = {}
        self._consumed: dict[str, tuple[float, UUID, str]] = {}

    def reset(self) -> None:
        self._claims.clear()
        self._consumed.clear()

    def _prune(self, now: float) -> None:
        expired_claims = [k for k, (exp, _) in self._claims.items() if exp <= now]
        for key in expired_claims:
            self._claims.pop(key, None)
        expired_consumed = [k for k, (exp, _, _) in self._consumed.items() if exp <= now]
        for key in expired_consumed:
            self._consumed.pop(key, None)

    async def save(self, claim: EmbedClaim, ttl_seconds: int) -> None:
        now = time.time()
        self._prune(now)
        self._claims[_digest_ref(claim.matter_ref)] = (now + ttl_seconds, claim)

    async def get(self, matter_ref: str) -> EmbedClaim | None:
        now = time.time()
        self._prune(now)
        entry = self._claims.get(_digest_ref(matter_ref))
        return entry[1] if entry else None

    async def consume(
        self,
        matter_ref: str,
        *,
        tenant_id: UUID,
        user_id: str,
    ) -> EmbedClaim | None:
        now = time.time()
        self._prune(now)
        key = _digest_ref(matter_ref)
        entry = self._claims.pop(key, None)
        if entry is None:
            return None
        exp, claim = entry
        self._consumed[key] = (max(exp, now + 300.0), tenant_id, user_id)
        return claim

    async def was_consumed_by(
        self,
        matter_ref: str,
        *,
        tenant_id: UUID,
        user_id: str,
    ) -> bool:
        now = time.time()
        self._prune(now)
        entry = self._consumed.get(_digest_ref(matter_ref))
        return entry is not None and entry[1] == tenant_id and entry[2] == user_id


class RedisEmbedClaimStore:
    """Redis-backed atomic single-use TTL store."""

    def __init__(self, redis_url: str) -> None:
        self._redis_url = redis_url

    def _client(self) -> Redis:
        return Redis.from_url(self._redis_url, decode_responses=True)

    async def save(self, claim: EmbedClaim, ttl_seconds: int) -> None:
        client = self._client()
        try:
            await client.set(
                f"{_KEY_PREFIX}{_digest_ref(claim.matter_ref)}",
                claim.to_json(),
                ex=ttl_seconds,
            )
        finally:
            await client.aclose()

    async def get(self, matter_ref: str) -> EmbedClaim | None:
        client = self._client()
        try:
            raw = await client.get(f"{_KEY_PREFIX}{_digest_ref(matter_ref)}")
        finally:
            await client.aclose()
        if not raw:
            return None
        return EmbedClaim.from_json(raw)

    async def consume(
        self,
        matter_ref: str,
        *,
        tenant_id: UUID,
        user_id: str,
    ) -> EmbedClaim | None:
        digest = _digest_ref(matter_ref)
        client = self._client()
        try:
            raw = await client.getdel(f"{_KEY_PREFIX}{digest}")
            if not raw:
                return None
            claim = EmbedClaim.from_json(raw)
            remaining = max(60, int((claim.expires_at - datetime.now(UTC)).total_seconds()))
            marker = json.dumps({"tenant_id": str(tenant_id), "user_id": user_id})
            await client.set(f"{_CONSUMED_PREFIX}{digest}", marker, ex=max(remaining, 300))
            return claim
        finally:
            await client.aclose()

    async def was_consumed_by(
        self,
        matter_ref: str,
        *,
        tenant_id: UUID,
        user_id: str,
    ) -> bool:
        digest = _digest_ref(matter_ref)
        client = self._client()
        try:
            raw = await client.get(f"{_CONSUMED_PREFIX}{digest}")
        finally:
            await client.aclose()
        if not raw:
            return False
        data = json.loads(raw)
        return str(data.get("tenant_id")) == str(tenant_id) and str(data.get("user_id")) == user_id


class EmbedClaimService:
    def __init__(self, store: EmbedClaimStore) -> None:
        self._store = store

    @staticmethod
    def validate_mint_request(
        *,
        subworkbench: str,
        project_id: UUID | None = None,
        script_id: UUID | None = None,
        control_version_id: UUID | None = None,
        variant_version_id: UUID | None = None,
        ttl_seconds: int = DEFAULT_CLAIM_TTL_SECONDS,
    ) -> None:
        if subworkbench not in ALLOWED_EMBED_SUBWORKBENCHES:
            raise EmbedClaimError(
                status=422,
                code="EMBED_SUBWORKBENCH_INVALID",
                title="Invalid embed sub-workbench",
                detail="Only review, timeline-diff, media-upload, and assets support embedded mode.",
            )
        if ttl_seconds < MIN_CLAIM_TTL_SECONDS or ttl_seconds > MAX_CLAIM_TTL_SECONDS:
            raise EmbedClaimError(
                status=422,
                code="INVALID_REQUEST",
                title="Invalid embed claim TTL",
                detail=f"ttl_seconds must be between {MIN_CLAIM_TTL_SECONDS} and {MAX_CLAIM_TTL_SECONDS}.",
            )
        if subworkbench in {"review", "media-upload"} and project_id is None:
            raise EmbedClaimError(
                status=422,
                code="INVALID_REQUEST",
                title="Missing project_id",
                detail=f"Sub-workbench '{subworkbench}' requires project_id.",
            )
        if subworkbench == "timeline-diff" and (
            script_id is None or control_version_id is None or variant_version_id is None
        ):
            raise EmbedClaimError(
                status=422,
                code="INVALID_REQUEST",
                title="Missing version diff references",
                detail="Sub-workbench 'timeline-diff' requires script_id, control_version_id, and variant_version_id.",
            )

    async def mint(
        self,
        *,
        subworkbench: str,
        tenant_id: UUID,
        user_id: str,
        project_id: UUID | None = None,
        script_id: UUID | None = None,
        control_version_id: UUID | None = None,
        variant_version_id: UUID | None = None,
        ttl_seconds: int = DEFAULT_CLAIM_TTL_SECONDS,
        context_pointers: EcosystemContextPointers | dict[str, Any] | None = None,
    ) -> EmbedClaim:
        self.validate_mint_request(
            subworkbench=subworkbench,
            project_id=project_id,
            script_id=script_id,
            control_version_id=control_version_id,
            variant_version_id=variant_version_id,
            ttl_seconds=ttl_seconds,
        )
        validated_ctx = (
            validate_context_pointers(
                context_pointers, authenticated_tenant_id=tenant_id
            ).to_dict()
            if context_pointers is not None
            else None
        )

        matter_ref = f"mr_{secrets.token_urlsafe(24)}"
        expires_at = datetime.now(UTC) + timedelta(seconds=ttl_seconds)
        claim = EmbedClaim(
            matter_ref=matter_ref,
            subworkbench=subworkbench,  # type: ignore[arg-type]
            tenant_id=tenant_id,
            user_id=user_id,
            project_id=project_id,
            script_id=script_id,
            control_version_id=control_version_id,
            variant_version_id=variant_version_id,
            expires_at=expires_at,
            context_pointers=validated_ctx,
        )
        await self._store.save(claim, ttl_seconds)
        return claim

    async def resolve_once(
        self,
        *,
        matter_ref: str,
        tenant_id: UUID,
        user_id: str,
        expected_subworkbench: str | None = None,
    ) -> EmbedClaim:
        if expected_subworkbench is not None and (
            expected_subworkbench not in ALLOWED_EMBED_SUBWORKBENCHES
        ):
            raise EmbedClaimError(
                status=422,
                code="EMBED_SUBWORKBENCH_INVALID",
                title="Invalid embed sub-workbench",
                detail="Only review, timeline-diff, media-upload, and assets support embedded mode.",
            )

        peeked = await self._store.get(matter_ref)
        if peeked is None:
            if await self._store.was_consumed_by(
                matter_ref, tenant_id=tenant_id, user_id=user_id
            ):
                raise EmbedClaimError(
                    status=410,
                    code="EMBED_CLAIM_EXPIRED",
                    title="Embed claim expired or already used",
                    detail="This one-time matter_ref has already been consumed or expired.",
                )
            raise EmbedClaimError(
                status=404,
                code="EMBED_CLAIM_NOT_FOUND",
                title="Embed claim not found",
                detail="The requested matter_ref was not found.",
            )

        if peeked.tenant_id != tenant_id or peeked.user_id != user_id:
            # No cross-tenant existence oracle and do not consume the other tenant's claim.
            raise EmbedClaimError(
                status=404,
                code="EMBED_CLAIM_NOT_FOUND",
                title="Embed claim not found",
                detail="The requested matter_ref was not found.",
            )

        if expected_subworkbench is not None and peeked.subworkbench != expected_subworkbench:
            raise EmbedClaimError(
                status=403,
                code="EMBED_SUBWORKBENCH_MISMATCH",
                title="Embed sub-workbench mismatch",
                detail="This matter_ref is bound to a different sub-workbench.",
            )

        consumed = await self._store.consume(
            matter_ref,
            tenant_id=tenant_id,
            user_id=user_id,
        )
        if consumed is None:
            raise EmbedClaimError(
                status=410,
                code="EMBED_CLAIM_EXPIRED",
                title="Embed claim expired or already used",
                detail="This one-time matter_ref has already been consumed or expired.",
            )
        if consumed.expires_at <= datetime.now(UTC):
            raise EmbedClaimError(
                status=410,
                code="EMBED_CLAIM_EXPIRED",
                title="Embed claim expired or already used",
                detail="This one-time matter_ref has expired.",
            )
        return consumed
