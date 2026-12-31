"""PostgreSQL-backed JSON-RPC 2.0 handler for `/mcp/v1` aligned with `sage-mcp-tools-v1`."""

from __future__ import annotations

import base64
import binascii
import hashlib
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.mcp_idempotency_repository import McpIdempotencyRepository
from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.studio_models import DirectUploadRecord
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.media.ffmpeg_contact_sheet import FfmpegContactSheet
from app.adapters.storage.object_store import DualWriteObjectStore, build_object_store
from app.application.delivery_envelopes import (
    DeliveryContentHashMismatch,
    DeliveryEnvelopeNotReady,
    DeliveryEnvelopeService,
)
from app.application.direct_uploads import require_verified_uploads
from app.application.points_ledger import (
    ArtifactWaivedNotDeliverableError,
    PointsLedgerService,
)
from app.application.products import ProductNotFoundError, ProductService
from app.application.video_project_facts import resolve_and_validate_binding
from app.application.video_project_reviews import (
    ReviewGateBlocked,
    VideoProjectReviewNotFound,
    VideoProjectReviewService,
)
from app.application.video_projects import (
    VideoProjectCommand,
    VideoProjectRunner,
    VideoProjectService,
)
from app.domain.common.canonical import canonical_digest
from app.domain.common.safe_projection import assert_safe_projection_value
from app.domain.products.entities import FactStatus
from app.domain.sage_contracts.error_codes import SOUL_SELLER_MESSAGES
from app.domain.sv_agent.errors import SeparationOfDutiesViolation
from app.domain.video.context_pointers import (
    ContextPointerValidationError,
    validate_context_pointers,
)
from app.domain.video.fact_gate import validate_exempt_text_output
from app.domain.video.projects import (
    FactBindingMode,
    FactBindingRequired,
    FactSelectionInvalid,
    FactSnapshotMismatch,
    FactSnapshotNotReady,
    SceneBriefInvalid,
    VideoProject,
    VideoProjectStatus,
)
from app.domain.video.review import ReviewThresholds
from app.domain.video.scenes import SceneKey, StepKey, scene_definition
from app.ports.points_ledger import CreditBalanceSnapshot
from app.settings import Settings

from .auth import McpPrincipal, sign_deliverable_token
from .models import McpAppealRecord, McpQuoteRecord, McpRunRecord, McpUploadRecord
from .registry import MCP_TOOLS_BY_NAME, list_public_mcp_tools
from .repository import McpAppealRepository, McpQuoteRunRepository, utc_month_string
from .workflows import (
    IDEMPOTENCY_WINDOW,
    WORKFLOW_BY_SLUG,
    get_workflow_by_slug,
    list_workflow_catalog,
    localize_workflow_description,
    localize_workflow_summary,
    quote_workflow_from_sell_card,
)

MAX_INPUT_IMAGE_BYTES = 20 * 1024 * 1024  # strictly < 20 MB per contract
MAX_APPEAL_IMAGE_BYTES = 5 * 1024 * 1024  # <= 5 MB per contract
MAX_APPEAL_FILES = 5
MAX_QUOTE_FILES = 20

_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_JPEG_MAGIC = b"\xff\xd8\xff"

_EXT_BY_IMAGE_MIME: dict[str, str] = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
}


class _NoopContactSheet:
    async def create(self, video_path: Path, output_path: Path) -> Path:
        del video_path
        return output_path


@dataclass(frozen=True, slots=True)
class McpServiceOutcome:
    payload: dict[str, Any]
    http_status: int
    action: str
    workflow_slug: str | None = None
    run_id: str | None = None
    result_label: str = "succeeded"
    error_code: str | None = None
    outbox_id: UUID | None = None


def _detect_image_mime(raw: bytes) -> str | None:
    if raw.startswith(_PNG_MAGIC):
        return "image/png"
    if raw.startswith(_JPEG_MAGIC):
        return "image/jpeg"
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    return None


def _jsonrpc_result(req_id: Any, result: dict[str, Any]) -> tuple[dict[str, Any], int]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}, 200


def _jsonrpc_error(
    req_id: Any,
    rpc_code: int,
    message: str,
    *,
    sage_code: str,
    http_status: int = 200,
    tool_error: str | None = None,
    extra_data: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], int]:
    data: dict[str, Any] = {"sage_code": sage_code, "http_status": http_status}
    if tool_error is not None:
        data["tool_error"] = tool_error
    if extra_data:
        data.update(extra_data)
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": rpc_code, "message": message, "data": data},
    }, http_status


def _tool_payload(data: dict[str, Any]) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": ""}], "structuredContent": data, "isError": False}


def _web_project_url(cfg: Settings, project_id: UUID) -> str:
    rel = f"/studio/projects/{project_id}"
    base = cfg.mcp_web_base_url.strip().rstrip("/")
    return f"{base}{rel}" if base else rel


def _web_product_url(cfg: Settings, product_id: UUID) -> str:
    rel = f"/products/{product_id}"
    base = cfg.mcp_web_base_url.strip().rstrip("/")
    return f"{base}{rel}" if base else rel


def build_mcp_object_store(cfg: Settings) -> tuple[Path, DualWriteObjectStore]:
    output_root = Path(cfg.video_project_output_dir).resolve()
    return output_root, build_object_store(
        output_root,
        bucket=cfg.cos_bucket,
        region=cfg.cos_region,
        secret_id=(cfg.cos_secret_id.get_secret_value() if cfg.cos_secret_id is not None else ""),
        secret_key=(
            cfg.cos_secret_key.get_secret_value() if cfg.cos_secret_key is not None else ""
        ),
        prefix=cfg.cos_prefix,
        legacy_read_prefixes=cfg.parsed_cos_legacy_read_prefixes(),
        default_presign_ttl_seconds=cfg.cos_presign_ttl_seconds,
    )


_build_object_store = build_mcp_object_store


def _build_review_service(
    session: AsyncSession,
    cfg: Settings,
    *,
    output_root: Path,
    object_store: DualWriteObjectStore,
) -> VideoProjectReviewService:
    return VideoProjectReviewService(
        session,
        output_root=output_root,
        thresholds=ReviewThresholds(
            max_duration_deviation_seconds=cfg.review_max_duration_deviation_seconds,
            warn_silence_ratio=cfg.review_warn_silence_ratio,
            max_silence_ratio=cfg.review_max_silence_ratio,
            max_peak_db=cfg.review_max_peak_db,
            max_black_seconds=cfg.review_max_black_seconds,
            min_subtitle_cues=cfg.review_min_subtitle_cues,
        ),
        contact_sheet=FfmpegContactSheet(timeout_seconds=cfg.media_contact_sheet_timeout_seconds),
        object_store=object_store,
    )


@dataclass(frozen=True, slots=True)
class _ProjectSyncOutcome:
    pending_gate: dict[str, str] | None = None
    web_action_url: str | None = None
    deliverables: dict[str, Any] | None = None
    credits_charged: int = 0
    waiver: dict[str, Any] | None = None
    deliverable_blocked: bool = False
    deliverable_block_code: str | None = None


def _serialize_run_record(
    run: McpRunRecord,
    *,
    appeal: McpAppealRecord | None = None,
    pending_gate: dict[str, str] | None = None,
    web_action_url: str | None = None,
    deliverables: dict[str, Any] | None = None,
    credits_charged: int | None = None,
    waiver: dict[str, Any] | None = None,
    deliverable_blocked: bool = False,
    deliverable_block_code: str | None = None,
    idempotent_replay: bool | None = None,
) -> dict[str, Any]:
    appeal_data: dict[str, Any] | None = None
    if appeal is not None:
        appeal_data = {
            "appeal_id": appeal.appeal_id,
            "status": appeal.status,
            "reason": appeal.reason,
            "created_at": appeal.created_at.isoformat(),
        }
    out: dict[str, Any] = {
        "run_id": run.run_id,
        "quote_id": run.quote_id,
        "workflow": run.workflow_slug,
        "status": run.status,
        "accepted": run.status == "accepted",
        "credit_ceiling": int(run.credit_ceiling),
        "credits_charged": int(credits_charged) if credits_charged is not None else 0,
        "price_card_version": run.sell_price_card_version,
        "provisional": bool(run.provisional),
        "appeal_deadline": run.appeal_deadline.isoformat() if run.appeal_deadline else None,
        "appeal": appeal_data,
        "created_at": run.created_at.isoformat(),
    }
    proj_id = run.owned_project_id or run.target_project_id
    if proj_id is not None:
        out["project_id"] = str(proj_id)
    if pending_gate is not None:
        out["pending_gate"] = pending_gate
    if web_action_url is not None:
        out["web_action_url"] = web_action_url
    if deliverables is not None:
        out["deliverables"] = deliverables
    if waiver is not None:
        out["waiver"] = waiver
    if deliverable_blocked:
        out["deliverable_blocked"] = True
        if deliverable_block_code is not None:
            out["deliverable_block_code"] = deliverable_block_code
    if idempotent_replay is not None:
        out["idempotent_replay"] = idempotent_replay
    return out


class McpService:
    """Authoritative PostgreSQL-backed MCP service (zero in-memory business state)."""

    def __init__(
        self,
        cfg: Settings,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._cfg = cfg
        self._clock = clock or (lambda: datetime.now(UTC))

    def _now(self) -> datetime:
        return self._clock()

    async def handle_request(
        self,
        body: Any,
        *,
        principal: McpPrincipal,
        session: AsyncSession | None = None,
    ) -> tuple[dict[str, Any], int]:
        outcome = await self.execute_request(body, principal=principal, session=session)
        return outcome.payload, outcome.http_status

    async def execute_request(
        self,
        body: Any,
        *,
        principal: McpPrincipal,
        session: AsyncSession | None = None,
    ) -> McpServiceOutcome:
        if not isinstance(body, dict) or body.get("jsonrpc") != "2.0":
            payload, st = _jsonrpc_error(
                None,
                -32600,
                "Invalid JSON-RPC 2.0 request.",
                sage_code="INVALID_REQUEST",
                http_status=400,
            )
            return McpServiceOutcome(
                payload=payload,
                http_status=st,
                action="mcp.invalid_rpc",
                result_label="refused",
                error_code="INVALID_REQUEST",
            )

        req_id = body.get("id")
        method = body.get("method")
        params = body.get("params") if body.get("params") is not None else {}
        if not isinstance(method, str) or not isinstance(params, dict):
            payload, st = _jsonrpc_error(
                req_id,
                -32600,
                "Invalid JSON-RPC method or params.",
                sage_code="INVALID_REQUEST",
                http_status=400,
            )
            return McpServiceOutcome(
                payload=payload,
                http_status=st,
                action="mcp.invalid_params",
                result_label="refused",
                error_code="INVALID_REQUEST",
            )

        if method == "initialize":
            payload, st = _jsonrpc_result(
                req_id,
                {
                    "protocolVersion": "2025-03-26",
                    "serverInfo": {"name": "product-video-workbench-mcp", "version": "1.4.0"},
                    "capabilities": {"tools": {"listChanged": False}},
                },
            )
            return McpServiceOutcome(payload=payload, http_status=st, action="mcp.initialize")

        if method == "tools/list":
            payload, st = _jsonrpc_result(
                req_id,
                {"tools": list_public_mcp_tools(include_stubs=False)},
            )
            return McpServiceOutcome(payload=payload, http_status=st, action="mcp.tools_list")

        if method == "tools/call":
            tool_name = params.get("name")
            arguments = params.get("arguments")
            if not isinstance(tool_name, str) or tool_name not in MCP_TOOLS_BY_NAME:
                payload, st = _jsonrpc_error(
                    req_id,
                    -32601,
                    f"Unknown MCP tool: {tool_name!r}",
                    sage_code="NOT_FOUND",
                    http_status=404,
                )
                return McpServiceOutcome(
                    payload=payload,
                    http_status=st,
                    action="mcp.unknown_tool",
                    result_label="failed",
                    error_code="NOT_FOUND",
                )
            if arguments is None:
                arguments = {}
            if not isinstance(arguments, dict):
                payload, st = _jsonrpc_error(
                    req_id,
                    -32602,
                    "Tool arguments must be an object.",
                    sage_code="INVALID_REQUEST",
                    http_status=400,
                )
                return McpServiceOutcome(
                    payload=payload,
                    http_status=st,
                    action=f"mcp.tool.{tool_name}",
                    result_label="failed",
                    error_code="INVALID_REQUEST",
                )
            return await self._call_tool(
                req_id,
                tool_name,
                arguments,
                principal=principal,
                session=session,
            )

        payload, st = _jsonrpc_error(
            req_id,
            -32601,
            f"Method not found: {method}",
            sage_code="METHOD_NOT_ALLOWED",
            http_status=404,
        )
        return McpServiceOutcome(
            payload=payload,
            http_status=st,
            action=f"mcp.method.{method[:32]}",
            result_label="refused",
            error_code="METHOD_NOT_ALLOWED",
        )

    async def _call_tool(
        self,
        req_id: Any,
        name: str,
        args: dict[str, Any],
        *,
        principal: McpPrincipal,
        session: AsyncSession | None,
    ) -> McpServiceOutcome:
        action = f"mcp.tool.{name}"
        spec = MCP_TOOLS_BY_NAME[name]
        if principal.read_only_cap and not spec["read_only"]:
            payload, st = _jsonrpc_error(
                req_id,
                -32003,
                SOUL_SELLER_MESSAGES["PERMISSION_TIER_EXCEEDS_STORE_BOUNDARY"],
                sage_code="PERMISSION_TIER_EXCEEDS_STORE_BOUNDARY",
                http_status=403,
            )
            return McpServiceOutcome(
                payload=payload,
                http_status=st,
                action=action,
                result_label="refused",
                error_code="PERMISSION_TIER_EXCEEDS_STORE_BOUNDARY",
            )

        if name == "sage_provide_input":
            payload, st = _jsonrpc_error(
                req_id,
                -32000,
                "ToolError('INPUT_NOT_NEEDED'): this workflow step does not accept extra input.",
                sage_code="INVALID_REQUEST",
                http_status=409,
                tool_error="INPUT_NOT_NEEDED",
            )
            return McpServiceOutcome(
                payload=payload,
                http_status=st,
                action=action,
                result_label="failed",
                error_code="INPUT_NOT_NEEDED",
            )

        if name == "sage_ad_diagnosis":
            return self._tool_ad_diagnosis(req_id, action=action)
        if name == "sage_search":
            return self._tool_search(req_id, args, action=action)
        if name == "sage_describe":
            return self._tool_describe(req_id, args, action=action)

        if not isinstance(session, AsyncSession):
            payload, st = _jsonrpc_error(
                req_id,
                -32000,
                SOUL_SELLER_MESSAGES["DATABASE_UNAVAILABLE"],
                sage_code="DATABASE_UNAVAILABLE",
                http_status=503,
            )
            return McpServiceOutcome(
                payload=payload,
                http_status=st,
                action=action,
                result_label="failed",
                error_code="DATABASE_UNAVAILABLE",
            )

        if name == "sage_upload":
            return await self._tool_upload(
                req_id, args, principal=principal, session=session, action=action
            )
        if name == "sage_quote":
            return await self._tool_quote(
                req_id, args, principal=principal, session=session, action=action
            )
        if name == "sage_run":
            return await self._tool_run(
                req_id, args, principal=principal, session=session, action=action
            )
        if name == "sage_get_run":
            return await self._tool_get_run(
                req_id, args, principal=principal, session=session, action=action
            )
        if name == "sage_accept":
            return await self._tool_accept(
                req_id, args, principal=principal, session=session, action=action
            )
        if name == "sage_appeal":
            return await self._tool_appeal(
                req_id, args, principal=principal, session=session, action=action
            )
        if name == "sage_balance":
            return await self._tool_balance(
                req_id, principal=principal, session=session, action=action
            )

        payload, st = _jsonrpc_error(
            req_id,
            -32601,
            f"Unsupported tool: {name}",
            sage_code="NOT_FOUND",
            http_status=404,
        )
        return McpServiceOutcome(
            payload=payload,
            http_status=st,
            action=action,
            result_label="failed",
            error_code="NOT_FOUND",
        )

    def _tool_search(
        self,
        req_id: Any,
        args: dict[str, Any],
        *,
        action: str,
    ) -> McpServiceOutcome:
        query = str(args.get("query") or "").strip().lower()
        scene = str(args.get("scene") or "").strip().lower()
        include_market = bool(args.get("include_market", False))
        lang = str(args.get("lang") or "zh").strip().lower()
        if lang not in {"zh", "en"}:
            lang = "zh"
        results = []
        for wf in list_workflow_catalog():
            if not include_market and not wf.get("available", False):
                continue
            if scene and wf["scene"] != scene:
                continue
            if query and (
                query not in wf["slug"].lower()
                and query not in wf["name_zh"].lower()
                and query not in wf["name_en"].lower()
            ):
                continue
            results.append(localize_workflow_summary(wf, lang=lang))
        payload, st = _jsonrpc_result(req_id, _tool_payload({"workflows": results}))
        return McpServiceOutcome(payload=payload, http_status=st, action=action)

    def _tool_describe(
        self,
        req_id: Any,
        args: dict[str, Any],
        *,
        action: str,
    ) -> McpServiceOutcome:
        slug = args.get("workflow")
        wf = get_workflow_by_slug(slug) if isinstance(slug, str) else None
        if wf is None:
            payload, st = _jsonrpc_error(
                req_id,
                -32004,
                SOUL_SELLER_MESSAGES["WORKFLOW_NOT_FOUND"],
                sage_code="WORKFLOW_NOT_FOUND",
                http_status=404,
            )
            return McpServiceOutcome(
                payload=payload,
                http_status=st,
                action=action,
                workflow_slug=slug if isinstance(slug, str) else None,
                result_label="failed",
                error_code="WORKFLOW_NOT_FOUND",
            )
        lang = str(args.get("lang") or "zh").strip().lower()
        if lang not in {"zh", "en"}:
            lang = "zh"
        payload, st = _jsonrpc_result(req_id, _tool_payload(localize_workflow_description(wf, lang=lang)))
        return McpServiceOutcome(
            payload=payload,
            http_status=st,
            action=action,
            workflow_slug=str(slug),
        )

    def _tool_ad_diagnosis(self, req_id: Any, *, action: str) -> McpServiceOutcome:
        payload, st = _jsonrpc_error(
            req_id,
            -32009,
            SOUL_SELLER_MESSAGES.get(
                "WORKFLOW_NOT_PREPARING",
                "工作流暂不可用：该工作流当前不在可报名状态。",
            ),
            sage_code="WORKFLOW_NOT_PREPARING",
            http_status=409,
            tool_error="AD_DIAGNOSIS_NOT_SUPPORTED",
        )
        return McpServiceOutcome(
            payload=payload,
            http_status=st,
            action=action,
            workflow_slug="sage_ad_diagnosis",
            result_label="refused",
            error_code="AD_DIAGNOSIS_NOT_SUPPORTED",
        )

    async def _tool_upload(
        self,
        req_id: Any,
        args: dict[str, Any],
        *,
        principal: McpPrincipal,
        session: AsyncSession,
        action: str,
    ) -> McpServiceOutcome:
        filename = args.get("filename")
        content_b64 = args.get("content_base64")
        purpose = str(args.get("purpose") or "input")
        if not isinstance(filename, str) or not filename.strip():
            payload, st = _jsonrpc_error(
                req_id, -32602, "filename is required.", sage_code="INPUT_INVALID", http_status=400
            )
            return McpServiceOutcome(
                payload=payload, http_status=st, action=action, result_label="failed", error_code="INPUT_INVALID"
            )
        if not isinstance(content_b64, str) or not content_b64:
            payload, st = _jsonrpc_error(
                req_id,
                -32602,
                "content_base64 is required.",
                sage_code="INPUT_INVALID",
                http_status=400,
            )
            return McpServiceOutcome(
                payload=payload, http_status=st, action=action, result_label="failed", error_code="INPUT_INVALID"
            )
        if purpose not in {"input", "appeal"}:
            payload, st = _jsonrpc_error(
                req_id,
                -32602,
                "purpose must be 'input' or 'appeal'.",
                sage_code="INPUT_INVALID",
                http_status=400,
            )
            return McpServiceOutcome(
                payload=payload, http_status=st, action=action, result_label="failed", error_code="INPUT_INVALID"
            )
        try:
            raw = base64.b64decode(content_b64, validate=True)
        except (binascii.Error, ValueError):
            payload, st = _jsonrpc_error(
                req_id,
                -32602,
                "content_base64 is not valid base64.",
                sage_code="INPUT_INVALID",
                http_status=400,
            )
            return McpServiceOutcome(
                payload=payload, http_status=st, action=action, result_label="failed", error_code="INPUT_INVALID"
            )
        if purpose == "input" and len(raw) >= MAX_INPUT_IMAGE_BYTES:
            payload, st = _jsonrpc_error(
                req_id,
                -32013,
                "Input image must be strictly smaller than 20 MB.",
                sage_code="desktop-request-too-large",
                http_status=413,
            )
            return McpServiceOutcome(
                payload=payload,
                http_status=st,
                action=action,
                result_label="refused",
                error_code="desktop-request-too-large",
            )
        if purpose == "appeal" and len(raw) > MAX_APPEAL_IMAGE_BYTES:
            payload, st = _jsonrpc_error(
                req_id,
                -32013,
                "Appeal image must not exceed 5 MB.",
                sage_code="desktop-request-too-large",
                http_status=413,
            )
            return McpServiceOutcome(
                payload=payload,
                http_status=st,
                action=action,
                result_label="refused",
                error_code="desktop-request-too-large",
            )
        mime_type = _detect_image_mime(raw)
        if mime_type is None:
            payload, st = _jsonrpc_error(
                req_id,
                -32602,
                "Only png, jpg, and webp images are accepted on /mcp/v1. "
                "Upload videos via POST /api/v1/video-projects/{project_id}/assets.",
                sage_code="INPUT_INVALID",
                http_status=400,
            )
            return McpServiceOutcome(
                payload=payload, http_status=st, action=action, result_label="failed", error_code="INPUT_INVALID"
            )

        now = self._now()
        sha256_hex = hashlib.sha256(raw).hexdigest()
        upload_id = uuid4()
        ext = _EXT_BY_IMAGE_MIME[mime_type]
        safe_name = f"mcp-{upload_id.hex[:12]}{ext}"
        object_key = f"tenants/{principal.tenant_id}/uploads/{upload_id}/{safe_name}"
        output_root, object_store = _build_object_store(self._cfg)
        target_path = (output_root / object_key).resolve()
        if not target_path.is_relative_to(output_root):
            payload, st = _jsonrpc_error(
                req_id, -32602, "Invalid upload path.", sage_code="INVALID_REQUEST", http_status=400
            )
            return McpServiceOutcome(
                payload=payload, http_status=st, action=action, result_label="failed", error_code="INVALID_REQUEST"
            )
        await object_store.put_bytes(object_key, raw, content_type=mime_type)

        max_bytes = MAX_APPEAL_IMAGE_BYTES if purpose == "appeal" else MAX_INPUT_IMAGE_BYTES - 1
        direct_rec = DirectUploadRecord(
            id=upload_id,
            tenant_id=principal.tenant_id,
            object_key=object_key,
            filename=filename.strip()[:180],
            declared_content_type=mime_type,
            declared_size_bytes=len(raw),
            max_size_bytes=max_bytes,
            purpose="product_image" if purpose == "input" else "shot_media",
            storage_backend=(
                "cos" if object_store.remote_enabled and object_store._remote is not None else "local"
            ),
            signature_nonce=secrets.token_hex(16),
            status="verified",
            actual_size_bytes=len(raw),
            verified_mime_type=mime_type,
            sha256=sha256_hex,
            verified_at=now,
            expires_at=now + timedelta(hours=24),
            created_at=now,
            updated_at=now,
        )
        session.add(direct_rec)
        await session.flush()

        file_id = f"file-{uuid4().hex[:16]}"
        mcp_upload = McpUploadRecord(
            file_id=file_id,
            tenant_id=principal.tenant_id,
            direct_upload_id=upload_id,
            purpose=purpose,
            sha256=sha256_hex,
            size_bytes=len(raw),
            mime_type=mime_type,
            created_at=now,
        )
        await McpQuoteRunRepository(session, tenant_id=principal.tenant_id).add_upload(mcp_upload)

        payload, st = _jsonrpc_result(
            req_id,
            _tool_payload(
                {
                    "file_id": file_id,
                    "mime_type": mime_type,
                    "purpose": purpose,
                    "size_bytes": len(raw),
                    "sha256": sha256_hex,
                }
            ),
        )
        return McpServiceOutcome(payload=payload, http_status=st, action=action)

    async def _check_b9_mcp_gates(
        self,
        req_id: Any,
        *,
        workflow: str,
        inputs: dict[str, Any],
        principal: McpPrincipal,
        session: AsyncSession,
        action: str,
    ) -> McpServiceOutcome | None:
        """Fail-closed B9 rights/feature/region/locale/AI-disclosure gate for MCP quote & run."""
        if workflow not in {"avatar-product-direct", "multilingual-dubbing"}:
            return None
        if not self._cfg.studio_feature_avatar_dubbing:
            payload, st = _jsonrpc_error(
                req_id,
                -32004,
                "Avatar and multilingual dubbing feature is not enabled.",
                sage_code="AVATAR_DUBBING_NOT_ENABLED",
                http_status=404,
            )
            return McpServiceOutcome(
                payload=payload,
                http_status=st,
                action=action,
                workflow_slug=workflow,
                result_label="refused",
                error_code="AVATAR_DUBBING_NOT_ENABLED",
            )
        from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

        from app.application.multilingual_dubbing import MultilingualDubbingService
        from app.application.talent_rights import TalentRightsService
        from app.domain.video.avatar_rights import (
            AiDisclosureError,
            TalentLicenseError,
            resolve_ai_disclosure_policy,
        )
        from app.domain.video.locales import (
            LocaleNotSupportedError,
            TargetRegionInvalidError,
            TargetRegionNotEnabledError,
            TargetRegionRequiredError,
            normalize_locale_bcp47,
            validate_enabled_target_region,
            validate_supported_dubbing_locale,
        )

        def _err(code: str, msg: str, status: int) -> McpServiceOutcome:
            payload, st = _jsonrpc_error(req_id, -32602, msg, sage_code=code, http_status=status)
            return McpServiceOutcome(
                payload=payload,
                http_status=st,
                action=action,
                workflow_slug=workflow,
                result_label="refused",
                error_code=code,
            )

        try:
            region = validate_enabled_target_region(inputs.get("target_region"), required=True)
            assert region is not None
            raw_locale = (
                inputs.get("target_locale")
                if workflow == "multilingual-dubbing"
                else inputs.get("locale") or "zh-CN"
            )
            norm_locale = validate_supported_dubbing_locale(
                str(raw_locale) if raw_locale is not None else None
            )
            visible_badge = inputs.get("visible_ai_badge")
            if visible_badge is not None and not isinstance(visible_badge, bool):
                visible_badge = None
            resolve_ai_disclosure_policy(
                target_region=region,
                locale=norm_locale,
                visible_badge=visible_badge,
                acknowledge_disclosure_responsibility=inputs.get(
                    "acknowledge_disclosure_responsibility"
                )
                is True,
            )
        except (
            LocaleNotSupportedError,
            TargetRegionRequiredError,
            TargetRegionInvalidError,
            TargetRegionNotEnabledError,
        ) as exc:
            return _err(exc.code, str(exc), 422)
        except AiDisclosureError as exc:
            return _err(exc.code, str(exc), exc.http_status)

        raw_bind = session.bind
        async_engine = (
            raw_bind
            if isinstance(raw_bind, AsyncEngine)
            else getattr(raw_bind, "engine", None)
        )
        audit_factory = (
            async_sessionmaker(async_engine, expire_on_commit=False)
            if isinstance(async_engine, AsyncEngine)
            else None
        )
        rights_svc = TalentRightsService(
            session,
            tenant_id=principal.tenant_id,
            audit_session_factory=audit_factory,
        )

        def _parse_opt_uuid(val: object) -> UUID | None:
            if val is None or str(val).strip() == "":
                return None
            return UUID(str(val))

        if workflow == "avatar-product-direct":
            try:
                avatar_id = _parse_opt_uuid(inputs.get("avatar_asset_id"))
            except (TypeError, ValueError):
                return _err("TALENT_LICENSE_NOT_FOUND", "Invalid avatar_asset_id UUID.", 422)
            try:
                await rights_svc.assert_authorized(
                    asset_id=avatar_id,
                    owner_scope=str(inputs.get("avatar_owner_scope") or "platform"),
                    expected_subject_type="avatar_likeness",
                    target_region=region,
                    locale=norm_locale,
                    shot_kind=str(inputs.get("shot_kind") or "avatar_talking_head"),
                    actor_id=principal.actor_id,
                    actor_channel="mcp",
                    action=f"mcp_{action}_avatar_rights_check",
                )
                voice_id = _parse_opt_uuid(inputs.get("voice_asset_id"))
                await rights_svc.assert_authorized(
                    asset_id=voice_id,
                    owner_scope=str(inputs.get("voice_owner_scope") or "platform"),
                    expected_subject_type="voice",
                    target_region=region,
                    locale=norm_locale,
                    shot_kind=str(inputs.get("shot_kind") or "avatar_talking_head"),
                    actor_id=principal.actor_id,
                    actor_channel="mcp",
                    action=f"mcp_{action}_voice_rights_check",
                )
            except (TalentLicenseError, ValueError) as exc:
                code = getattr(exc, "code", "TALENT_LICENSE_NOT_FOUND")
                http_st = getattr(exc, "http_status", 422)
                return _err(str(code), str(exc), int(http_st))
        else:
            raw_pid = inputs.get("project_id")
            try:
                src_pid = UUID(str(raw_pid))
            except (TypeError, ValueError):
                return _err("INPUT_INVALID", "inputs.project_id must be a valid UUID.", 400)
            src_proj = await VideoProjectRepository(session, tenant_id=principal.tenant_id).get(src_pid)
            if src_proj is None:
                return _err("NOT_FOUND", SOUL_SELLER_MESSAGES["NOT_FOUND"], 404)
            src_locale = normalize_locale_bcp47(
                str(src_proj.brief.get("language") or "zh-CN")
                if isinstance(src_proj.brief, dict)
                else "zh-CN"
            )
            if norm_locale == src_locale:
                return _err(
                    "DERIVE_LOCALE_SAME_AS_SOURCE",
                    f"Target locale {norm_locale} must differ from source locale {src_locale}.",
                    422,
                )
            try:
                voice_id = _parse_opt_uuid(inputs.get("voice_asset_id"))
                await rights_svc.assert_authorized(
                    asset_id=voice_id,
                    owner_scope=str(inputs.get("voice_owner_scope") or "platform"),
                    expected_subject_type="voice",
                    target_region=region,
                    locale=norm_locale,
                    shot_kind=(
                        "avatar_talking_head"
                        if inputs.get("derivation_mode") == "dub_and_lipsync"
                        else "standard_gen"
                    ),
                    actor_id=principal.actor_id,
                    actor_channel="mcp",
                    action=f"mcp_{action}_voice_rights_check",
                )
                if (
                    inputs.get("derivation_mode") == "dub_and_lipsync"
                    or inputs.get("avatar_asset_id") is not None
                ):
                    avatar_id = _parse_opt_uuid(inputs.get("avatar_asset_id"))
                    await rights_svc.assert_authorized(
                        asset_id=avatar_id,
                        owner_scope=str(inputs.get("avatar_owner_scope") or "platform"),
                        expected_subject_type="avatar_likeness",
                        target_region=region,
                        locale=norm_locale,
                        shot_kind="avatar_talking_head",
                        actor_id=principal.actor_id,
                        actor_channel="mcp",
                        action=f"mcp_{action}_avatar_rights_check",
                    )
            except (TalentLicenseError, ValueError) as exc:
                code = getattr(exc, "code", "TALENT_LICENSE_NOT_FOUND")
                http_st = getattr(exc, "http_status", 422)
                return _err(str(code), str(exc), int(http_st))
            if (
                src_proj.fact_binding_mode is FactBindingMode.BOUND
                and src_proj.fact_snapshot_id is not None
                and src_proj.selected_fact_ids
            ):
                from app.adapters.db.repositories import ProductRepository

                all_facts = await ProductRepository(session).list_facts(src_proj.fact_snapshot_id)
                sel_set = set(src_proj.selected_fact_ids)
                sel_facts = [f for f in all_facts if f.id in sel_set]
                if sel_facts:
                    confirmed_map = await MultilingualDubbingService(
                        session, tenant_id=principal.tenant_id
                    ).get_confirmed_translations_map(
                        snapshot_id=src_proj.fact_snapshot_id,
                        facts=sel_facts,
                        locale=norm_locale,
                    )
                    missing = [f for f in sel_facts if f.id not in confirmed_map]
                    if missing:
                        return _err(
                            "FACT_TRANSLATION_UNCONFIRMED",
                            f"Human-confirmed translations required for locale {norm_locale}.",
                            422,
                        )
        return None

    async def _validate_workflow_inputs(
        self,
        req_id: Any,
        *,
        workflow: str,
        inputs: dict[str, Any],
        file_ids: list[str],
        principal: McpPrincipal,
        session: AsyncSession,
        action: str,
    ) -> tuple[dict[str, Any] | None, McpServiceOutcome | None]:
        """Validate scene inputs, confirmed/locked facts, and context pointers."""
        try:
            ctx_ptrs = validate_context_pointers(
                inputs.get("context_pointers"),
                authenticated_tenant_id=principal.tenant_id,
            )
        except ContextPointerValidationError as exc:
            st = 409 if exc.code == "ACCOUNT_MISMATCH" else 422
            payload, _ = _jsonrpc_error(
                req_id, -32602, exc.detail, sage_code=exc.code, http_status=st
            )
            return None, McpServiceOutcome(
                payload=payload,
                http_status=st,
                action=action,
                workflow_slug=workflow,
                result_label="refused",
                error_code=exc.code,
            )

        wf = WORKFLOW_BY_SLUG[workflow]
        scene_key: SceneKey | None = wf.get("scene_key")
        if scene_key is None:
            if workflow == "video-quality-review":
                raw_pid = inputs.get("project_id")
                try:
                    target_pid = UUID(str(raw_pid))
                except (TypeError, ValueError):
                    payload, st = _jsonrpc_error(
                        req_id,
                        -32602,
                        "inputs.project_id must be a valid UUID.",
                        sage_code="INPUT_INVALID",
                        http_status=400,
                    )
                    return None, McpServiceOutcome(
                        payload=payload,
                        http_status=st,
                        action=action,
                        workflow_slug=workflow,
                        result_label="failed",
                        error_code="INPUT_INVALID",
                    )
                proj = await VideoProjectRepository(session).get(target_pid)
                if proj is None:
                    payload, st = _jsonrpc_error(
                        req_id,
                        -32004,
                        SOUL_SELLER_MESSAGES["NOT_FOUND"],
                        sage_code="NOT_FOUND",
                        http_status=404,
                    )
                    return None, McpServiceOutcome(
                        payload=payload,
                        http_status=st,
                        action=action,
                        workflow_slug=workflow,
                        result_label="failed",
                        error_code="NOT_FOUND",
                    )
                return {"target_project_id": target_pid, "context_pointers": ctx_ptrs.to_dict()}, None

            script_text = inputs.get("script_text")
            if not isinstance(script_text, str) or not script_text.strip():
                payload, st = _jsonrpc_error(
                    req_id,
                    -32602,
                    "inputs.script_text is required.",
                    sage_code="INPUT_INVALID",
                    http_status=400,
                )
                return None, McpServiceOutcome(
                    payload=payload,
                    http_status=st,
                    action=action,
                    workflow_slug=workflow,
                    result_label="failed",
                    error_code="INPUT_INVALID",
                )
            return {
                "script_text": script_text.strip(),
                "product_id": inputs.get("product_id"),
                "context_pointers": ctx_ptrs.to_dict(),
            }, None

        scene_def = scene_definition(scene_key)
        bound_product_id: UUID | None = None
        bound_snapshot_id: UUID | None = None
        bound_fact_ids: tuple[UUID, ...] = ()
        fact_mode = FactBindingMode.EXEMPT
        brief: dict[str, Any] = {
            "aspect_ratio": str(inputs.get("aspect_ratio") or "9:16"),
            "duration_seconds": int(inputs.get("duration_seconds") or 15),
        }

        if scene_def.fact_binding_required:
            raw_prod_id = inputs.get("product_id")
            if raw_prod_id is None or not str(raw_prod_id).strip():
                payload, st = _jsonrpc_error(
                    req_id,
                    -32009,
                    "必须绑定商品并具备至少一条已确认(confirmed)或已锁定(locked)的卖点，禁止直接使用未确认纯文本卖点。",
                    sage_code="INVALID_REQUEST",
                    http_status=409,
                    tool_error="FACT_BINDING_REQUIRED",
                )
                return None, McpServiceOutcome(
                    payload=payload,
                    http_status=st,
                    action=action,
                    workflow_slug=workflow,
                    result_label="refused",
                    error_code="FACT_BINDING_REQUIRED",
                )
            try:
                product_uuid = UUID(str(raw_prod_id))
            except (TypeError, ValueError):
                payload, st = _jsonrpc_error(
                    req_id,
                    -32602,
                    "inputs.product_id must be a valid UUID.",
                    sage_code="INPUT_INVALID",
                    http_status=400,
                )
                return None, McpServiceOutcome(
                    payload=payload,
                    http_status=st,
                    action=action,
                    workflow_slug=workflow,
                    result_label="failed",
                    error_code="INPUT_INVALID",
                )
            try:
                product_view = await ProductService(session).get_product(product_uuid)
            except ProductNotFoundError:
                payload, st = _jsonrpc_error(
                    req_id,
                    -32004,
                    SOUL_SELLER_MESSAGES["NOT_FOUND"],
                    sage_code="NOT_FOUND",
                    http_status=404,
                )
                return None, McpServiceOutcome(
                    payload=payload,
                    http_status=st,
                    action=action,
                    workflow_slug=workflow,
                    result_label="failed",
                    error_code="NOT_FOUND",
                )

            eligible_facts = [
                f
                for f in product_view.facts
                if f.claim_type != "promotion"
                and f.status in {FactStatus.CONFIRMED, FactStatus.LOCKED}
            ]
            if not eligible_facts:
                confirm_url = _web_product_url(self._cfg, product_uuid)
                payload, st = _jsonrpc_error(
                    req_id,
                    -32009,
                    "当前商品尚无已确认(confirmed)或已锁定(locked)卖点，请先在网页端确认卖点后再运行。",
                    sage_code="REVIEW_REQUIRED",
                    http_status=409,
                    tool_error="FACT_SNAPSHOT_NOT_READY",
                    extra_data={"confirmation_url": confirm_url},
                )
                return None, McpServiceOutcome(
                    payload=payload,
                    http_status=st,
                    action=action,
                    workflow_slug=workflow,
                    result_label="refused",
                    error_code="FACT_SNAPSHOT_NOT_READY",
                )

            selected_ids = tuple(f.id for f in eligible_facts)
            try:
                binding = await resolve_and_validate_binding(
                    session,
                    scene=scene_key,
                    product_id=product_uuid,
                    fact_snapshot_id=product_view.snapshot.id,
                    selected_fact_ids=selected_ids,
                )
            except (
                FactBindingRequired,
                FactSnapshotNotReady,
                FactSnapshotMismatch,
                FactSelectionInvalid,
            ) as exc:
                payload, st = _jsonrpc_error(
                    req_id,
                    -32009,
                    str(exc),
                    sage_code="REVIEW_REQUIRED",
                    http_status=409,
                    tool_error=exc.code,
                    extra_data={"confirmation_url": _web_product_url(self._cfg, product_uuid)},
                )
                return None, McpServiceOutcome(
                    payload=payload,
                    http_status=st,
                    action=action,
                    workflow_slug=workflow,
                    result_label="refused",
                    error_code=exc.code,
                )

            fact_mode = binding.mode
            bound_product_id = binding.product_id
            bound_snapshot_id = binding.fact_snapshot_id
            bound_fact_ids = binding.selected_fact_ids

            claims_list = [f.claim for f in eligible_facts[:8]]
            title_default = str(inputs.get("product_name") or product_view.snapshot.title)[:160]
            if scene_key is SceneKey.S1_PRODUCT_DIRECT:
                brief.update(
                    {
                        "product_name": title_default,
                        "selling_points": claims_list,
                        "usage_scene": str(inputs.get("usage_scene") or "日常电商展示"),
                        "tone": str(inputs.get("tone") or "简洁真诚"),
                    }
                )
            elif scene_key is SceneKey.S2_BRAND_CAMPAIGN:
                brief.update(
                    {
                        "brand_package": str(inputs.get("brand_package") or title_default),
                        "campaign_theme": str(inputs.get("campaign_theme") or title_default),
                        "key_message": str(inputs.get("key_message") or claims_list[0]),
                        "target_audience": str(inputs.get("target_audience") or "主力消费人群"),
                    }
                )
            elif scene_key is SceneKey.S3_INFLUENCER_REMIX:
                brief.update(
                    {
                        "product_to_feature": title_default,
                        "influencer_name": str(inputs.get("influencer_name") or "创作者示例"),
                        "product_url": str(inputs.get("product_url") or "https://store.example.test"),
                        "cta_text": str(inputs.get("cta_text") or "点击了解更多"),
                        "selling_points": claims_list,
                    }
                )
            elif scene_key is SceneKey.S4_LIVE_SHOOT:
                brief.update(
                    {
                        "brand_package": str(inputs.get("brand_package") or title_default),
                        "brand_name": str(inputs.get("brand_name") or title_default),
                        "cta_text": str(inputs.get("cta_text") or "立即选购"),
                        "selling_points": claims_list,
                    }
                )
            elif scene_key is SceneKey.S5_BRAND_VLOG:
                brief.update(
                    {
                        "product_sku": str(inputs.get("product_sku") or title_default),
                        "model_identity": str(inputs.get("model_identity") or "品牌主播"),
                        "scene": str(inputs.get("scene") or "日常居家场景"),
                        "story_direction": str(inputs.get("story_direction") or claims_list[0]),
                    }
                )
        else:
            prompt = inputs.get("prompt")
            if not isinstance(prompt, str) or not prompt.strip():
                payload, st = _jsonrpc_error(
                    req_id,
                    -32602,
                    "inputs.prompt is required for fast-draft.",
                    sage_code="INPUT_INVALID",
                    http_status=400,
                )
                return None, McpServiceOutcome(
                    payload=payload,
                    http_status=st,
                    action=action,
                    workflow_slug=workflow,
                    result_label="failed",
                    error_code="INPUT_INVALID",
                )
            brief["prompt"] = prompt.strip()

        if file_ids:
            brief["mcp_file_ids"] = list(file_ids)

        return {
            "scene_key": scene_key,
            "title": str(
                inputs.get("title")
                or inputs.get("product_name")
                or brief.get("prompt")
                or workflow
            )[:160],
            "brief": brief,
            "product_id": bound_product_id,
            "fact_snapshot_id": bound_snapshot_id,
            "fact_binding_mode": fact_mode,
            "selected_fact_ids": bound_fact_ids,
            "context_pointers": ctx_ptrs.to_dict(),
        }, None

    async def _tool_quote(
        self,
        req_id: Any,
        args: dict[str, Any],
        *,
        principal: McpPrincipal,
        session: AsyncSession,
        action: str,
    ) -> McpServiceOutcome:
        workflow = args.get("workflow")
        inputs = args.get("inputs")
        file_ids = args.get("file_ids") or []
        if not isinstance(workflow, str) or workflow not in WORKFLOW_BY_SLUG:
            payload, st = _jsonrpc_error(
                req_id,
                -32004,
                SOUL_SELLER_MESSAGES["WORKFLOW_NOT_FOUND"],
                sage_code="WORKFLOW_NOT_FOUND",
                http_status=404,
            )
            return McpServiceOutcome(
                payload=payload,
                http_status=st,
                action=action,
                workflow_slug=workflow if isinstance(workflow, str) else None,
                result_label="failed",
                error_code="WORKFLOW_NOT_FOUND",
            )
        if not isinstance(inputs, dict):
            payload, st = _jsonrpc_error(
                req_id, -32602, "inputs must be an object.", sage_code="INPUT_INVALID", http_status=400
            )
            return McpServiceOutcome(
                payload=payload,
                http_status=st,
                action=action,
                workflow_slug=workflow,
                result_label="failed",
                error_code="INPUT_INVALID",
            )
        if not isinstance(file_ids, list) or len(file_ids) > MAX_QUOTE_FILES:
            payload, st = _jsonrpc_error(
                req_id,
                -32602,
                "file_ids must be a list of at most 20 items.",
                sage_code="INPUT_INVALID",
                http_status=400,
            )
            return McpServiceOutcome(
                payload=payload,
                http_status=st,
                action=action,
                workflow_slug=workflow,
                result_label="failed",
                error_code="INPUT_INVALID",
            )
        normalized_fids = [str(f) for f in file_ids]
        repo = McpQuoteRunRepository(session, tenant_id=principal.tenant_id)
        found_uploads = await repo.list_uploads(normalized_fids)
        by_fid = {u.file_id: u for u in found_uploads}
        for fid in normalized_fids:
            u = by_fid.get(fid)
            if u is None or u.purpose != "input":
                payload, st = _jsonrpc_error(
                    req_id,
                    -32004,
                    f"Referenced input file not found: {fid!r}",
                    sage_code="NOT_FOUND",
                    http_status=404,
                )
                return McpServiceOutcome(
                    payload=payload,
                    http_status=st,
                    action=action,
                    workflow_slug=workflow,
                    result_label="failed",
                    error_code="NOT_FOUND",
                )

        b9_outcome = await self._check_b9_mcp_gates(
            req_id,
            workflow=workflow,
            inputs=inputs,
            principal=principal,
            session=session,
            action=action,
        )
        if b9_outcome is not None:
            return b9_outcome

        _, invalid_outcome = await self._validate_workflow_inputs(
            req_id,
            workflow=workflow,
            inputs=inputs,
            file_ids=normalized_fids,
            principal=principal,
            session=session,
            action=action,
        )
        if invalid_outcome is not None:
            return invalid_outcome

        b9_ver = (
            self._cfg.avatar_dubbing_sell_price_card_version
            if workflow in {"avatar-product-direct", "multilingual-dubbing"}
            else None
        )
        sell_quote = quote_workflow_from_sell_card(workflow, version=b9_ver)
        estimated_credits = int(sell_quote.credits)
        credit_ceiling = estimated_credits
        provisional = bool(sell_quote.provisional)
        sell_price_card_version = sell_quote.version
        exceeds_single_run_cap = (
            principal.single_run_cap >= 0 and estimated_credits > principal.single_run_cap
        )
        now = self._now()
        expires_at = now + timedelta(seconds=self._cfg.mcp_quote_ttl_seconds)
        quote_id = f"quote-{uuid4().hex[:16]}"
        inputs_digest = canonical_digest({"workflow": workflow, "inputs": inputs, "file_ids": normalized_fids})

        rec = McpQuoteRecord(
            quote_id=quote_id,
            tenant_id=principal.tenant_id,
            key_id=principal.key_id,
            actor_id=principal.actor_id,
            workflow_slug=workflow,
            inputs_json=dict(inputs),
            inputs_digest=inputs_digest,
            file_ids=normalized_fids,
            estimated_credits=estimated_credits,
            credit_ceiling=credit_ceiling,
            sell_price_card_version=sell_price_card_version,
            provisional=provisional,
            exceeds_single_run_cap=exceeds_single_run_cap,
            consumed_by_run_id=None,
            consumed_at=None,
            expires_at=expires_at,
            created_at=now,
        )
        await repo.add_quote(rec)

        result_data: dict[str, Any] = {
            "quote_id": quote_id,
            "workflow": workflow,
            "estimated_credits": estimated_credits,
            "credit_ceiling": credit_ceiling,
            "price_card_version": sell_price_card_version,
            "provisional": provisional,
            "single_run_cap": principal.single_run_cap,
            "exceeds_single_run_cap": exceeds_single_run_cap,
            "expires_at": expires_at.isoformat(),
            "requires_user_confirmation": estimated_credits > 0,
        }
        if exceeds_single_run_cap:
            result_data["hint"] = "预计点数超过当前密钥单次上限，请在网页端发起或调高这把 Key 的单次上限。"
        payload, st = _jsonrpc_result(req_id, _tool_payload(result_data))
        return McpServiceOutcome(
            payload=payload,
            http_status=st,
            action=action,
            workflow_slug=workflow,
        )

    async def _tool_run(
        self,
        req_id: Any,
        args: dict[str, Any],
        *,
        principal: McpPrincipal,
        session: AsyncSession,
        action: str,
    ) -> McpServiceOutcome:
        quote_id = args.get("quote_id")
        idem_key = args.get("idempotency_key")
        if not isinstance(quote_id, str) or not quote_id.strip():
            payload, st = _jsonrpc_error(
                req_id, -32602, "quote_id is required.", sage_code="INPUT_INVALID", http_status=400
            )
            return McpServiceOutcome(
                payload=payload, http_status=st, action=action, result_label="failed", error_code="INPUT_INVALID"
            )
        if not isinstance(idem_key, str) or not idem_key.strip():
            payload, st = _jsonrpc_error(
                req_id,
                -32602,
                "idempotency_key is required.",
                sage_code="INPUT_INVALID",
                http_status=400,
            )
            return McpServiceOutcome(
                payload=payload, http_status=st, action=action, result_label="failed", error_code="INPUT_INVALID"
            )
        quote_id = quote_id.strip()
        idem_key = idem_key.strip()
        if len(quote_id) > 64:
            payload, st = _jsonrpc_error(
                req_id,
                -32602,
                "quote_id must be at most 64 characters.",
                sage_code="INPUT_INVALID",
                http_status=400,
            )
            return McpServiceOutcome(
                payload=payload, http_status=st, action=action, result_label="failed", error_code="INPUT_INVALID"
            )
        if len(idem_key.encode("utf-8")) > 255:
            payload, st = _jsonrpc_error(
                req_id,
                -32602,
                "idempotency_key must be at most 255 bytes.",
                sage_code="INPUT_INVALID",
                http_status=400,
            )
            return McpServiceOutcome(
                payload=payload, http_status=st, action=action, result_label="failed", error_code="INPUT_INVALID"
            )

        idem_repo = McpIdempotencyRepository()
        mcp_repo = McpQuoteRunRepository(session, tenant_id=principal.tenant_id)
        now = self._now()
        expires_at = now + IDEMPOTENCY_WINDOW

        await idem_repo.delete_expired_key(
            session,
            tenant_id=principal.tenant_id,
            idempotency_key=idem_key,
            now=now,
        )
        claimed_id = await idem_repo.try_claim(
            session,
            tenant_id=principal.tenant_id,
            idempotency_key=idem_key,
            quote_id=quote_id,
            now=now,
            expires_at=expires_at,
        )
        if claimed_id is None:
            existing = await idem_repo.get_by_key(
                session,
                tenant_id=principal.tenant_id,
                idempotency_key=idem_key,
            )
            if (
                existing is None
                or existing.quote_id != quote_id
                or existing.status != "completed"
                or existing.response_payload is None
            ):
                payload, st = _jsonrpc_error(
                    req_id,
                    -32009,
                    SOUL_SELLER_MESSAGES["IDEMPOTENCY_CONFLICT"],
                    sage_code="IDEMPOTENCY_CONFLICT",
                    http_status=409,
                )
                return McpServiceOutcome(
                    payload=payload,
                    http_status=st,
                    action=action,
                    result_label="refused",
                    error_code="IDEMPOTENCY_CONFLICT",
                )
            replay = dict(existing.response_payload)
            replay["idempotent_replay"] = True
            payload, st = _jsonrpc_result(req_id, _tool_payload(replay))
            return McpServiceOutcome(
                payload=payload,
                http_status=st,
                action=action,
                workflow_slug=str(replay.get("workflow") or ""),
                run_id=str(replay.get("run_id") or ""),
            )

        # We own pending idempotency claim inside this transaction; lock quote & check rules.
        quote = await mcp_repo.get_quote_for_update(quote_id)
        if quote is None:
            await idem_repo.release_pending(session, tenant_id=principal.tenant_id, record_id=claimed_id)
            payload, st = _jsonrpc_error(
                req_id,
                -32004,
                SOUL_SELLER_MESSAGES["QUOTE_NOT_FOUND"],
                sage_code="QUOTE_NOT_FOUND",
                http_status=404,
            )
            return McpServiceOutcome(
                payload=payload,
                http_status=st,
                action=action,
                result_label="failed",
                error_code="QUOTE_NOT_FOUND",
            )

        if quote.expires_at <= now:
            await idem_repo.release_pending(session, tenant_id=principal.tenant_id, record_id=claimed_id)
            payload, st = _jsonrpc_error(
                req_id,
                -32009,
                "当前报价已过期，请重新发起报价后再运行。",
                sage_code="PLAN_SNAPSHOT_MISMATCH",
                http_status=409,
                tool_error="QUOTE_EXPIRED",
            )
            return McpServiceOutcome(
                payload=payload,
                http_status=st,
                action=action,
                workflow_slug=quote.workflow_slug,
                result_label="refused",
                error_code="QUOTE_EXPIRED",
            )

        if quote.consumed_by_run_id is not None:
            await idem_repo.release_pending(session, tenant_id=principal.tenant_id, record_id=claimed_id)
            payload, st = _jsonrpc_error(
                req_id,
                -32009,
                SOUL_SELLER_MESSAGES["IDEMPOTENCY_CONFLICT"],
                sage_code="IDEMPOTENCY_CONFLICT",
                http_status=409,
            )
            return McpServiceOutcome(
                payload=payload,
                http_status=st,
                action=action,
                workflow_slug=quote.workflow_slug,
                result_label="refused",
                error_code="IDEMPOTENCY_CONFLICT",
            )

        # Re-check B9 rights, feature flag, region/locale, and AI disclosure BEFORE holding credits or enqueueing outbox.
        b9_run_outcome = await self._check_b9_mcp_gates(
            req_id,
            workflow=quote.workflow_slug,
            inputs=dict(quote.inputs_json or {}),
            principal=principal,
            session=session,
            action="run",
        )
        if b9_run_outcome is not None:
            await idem_repo.release_pending(session, tenant_id=principal.tenant_id, record_id=claimed_id)
            return b9_run_outcome

        # Enforce single-run cap (both stored flag and live calling key cap).
        exceeds_cap = quote.exceeds_single_run_cap or (
            principal.single_run_cap >= 0 and quote.estimated_credits > principal.single_run_cap
        )
        if exceeds_cap:
            await idem_repo.release_pending(session, tenant_id=principal.tenant_id, record_id=claimed_id)
            payload, st = _jsonrpc_error(
                req_id,
                -32009,
                "预计点数超过当前密钥单次上限，请在网页端发起或调高这把 Key 的单次上限。",
                sage_code="MEMBER_SHARED_CAP_REACHED",
                http_status=409,
                tool_error="SINGLE_RUN_CAP_EXCEEDED",
                extra_data={"hint": "请在网页端发起或调高这把 Key 的单次上限"},
            )
            return McpServiceOutcome(
                payload=payload,
                http_status=st,
                action=action,
                workflow_slug=quote.workflow_slug,
                result_label="refused",
                error_code="SINGLE_RUN_CAP_EXCEEDED",
            )

        # Serialize concurrent billed launches on the tenant ledger lock (before video_projects)
        # and verify available credits net of B4 ledger holds + active MCP in-flight ceilings.
        if quote.estimated_credits > 0:
            ledger_repo = PointsLedgerRepository(session, tenant_id=principal.tenant_id)
            await ledger_repo.lock_tenant_account(billing_account_id=principal.account_id)
            _bal, _in_flight_hold, effective_available, _limit = (
                await self.compute_effective_balance_credits(
                    session, tenant_id=principal.tenant_id
                )
            )
            if effective_available < quote.estimated_credits:
                await idem_repo.release_pending(
                    session, tenant_id=principal.tenant_id, record_id=claimed_id
                )
                payload, st = _jsonrpc_error(
                    req_id,
                    -32009,
                    SOUL_SELLER_MESSAGES.get(
                        "INSUFFICIENT_CREDITS",
                        "点数余额不足，请补充额度或调整规格后再试。",
                    ),
                    sage_code="INSUFFICIENT_CREDITS",
                    http_status=409,
                    tool_error="INSUFFICIENT_CREDITS",
                    extra_data={
                        "available_credits": effective_available,
                        "required_credits": int(quote.estimated_credits),
                    },
                )
                return McpServiceOutcome(
                    payload=payload,
                    http_status=st,
                    action=action,
                    workflow_slug=quote.workflow_slug,
                    result_label="refused",
                    error_code="INSUFFICIENT_CREDITS",
                )

        utc_month = utc_month_string(now)
        if principal.key_id is not None and quote.estimated_credits > 0:
            used = await mcp_repo.get_key_monthly_usage(principal.key_id, utc_month)
            if used + quote.estimated_credits > principal.key_monthly_budget:
                await idem_repo.release_pending(
                    session, tenant_id=principal.tenant_id, record_id=claimed_id
                )
                payload, st = _jsonrpc_error(
                    req_id,
                    -32009,
                    SOUL_SELLER_MESSAGES["MEMBER_SHARED_CAP_REACHED"],
                    sage_code="MEMBER_SHARED_CAP_REACHED",
                    http_status=409,
                    tool_error="KEY_MONTHLY_BUDGET_EXCEEDED",
                )
                return McpServiceOutcome(
                    payload=payload,
                    http_status=st,
                    action=action,
                    workflow_slug=quote.workflow_slug,
                    result_label="refused",
                    error_code="KEY_MONTHLY_BUDGET_EXCEEDED",
                )

        # B8 / AD-11: enforce principal.monthly_credit_budget + unified tenant quotas.
        if quote.estimated_credits > 0:
            from app.application.tenant_quotas import TenantQuotaService
            from app.ports.tenant_quota import QuotaExceededError

            quota_svc = TenantQuotaService(session, tenant_id=principal.tenant_id)
            try:
                await quota_svc.enforce_mcp_monthly_budget(
                    tenant_monthly_budget=principal.monthly_credit_budget,
                    required_credits=int(quote.estimated_credits),
                    now=now,
                )
                await quota_svc.enforce_credit_quotas(
                    required_credits=int(quote.estimated_credits),
                    channel="mcp",
                    now=now,
                )
            except QuotaExceededError as exc:
                await idem_repo.release_pending(
                    session, tenant_id=principal.tenant_id, record_id=claimed_id
                )
                extra: dict[str, Any] = exc.to_details()
                payload, st = _jsonrpc_error(
                    req_id,
                    -32009,
                    str(exc),
                    sage_code="MEMBER_SHARED_CAP_REACHED"
                    if "MONTHLY" in exc.code or "SINGLE_RUN" in exc.code
                    else "RATE_LIMITED",
                    http_status=exc.http_status,
                    tool_error=exc.code,
                    extra_data=extra,
                )
                return McpServiceOutcome(
                    payload=payload,
                    http_status=st,
                    action=action,
                    workflow_slug=quote.workflow_slug,
                    result_label="refused",
                    error_code=exc.code,
                )

        # Re-validate facts, uploads & inputs against current DB snapshot before project creation.
        validated, invalid_outcome = await self._validate_workflow_inputs(
            req_id,
            workflow=quote.workflow_slug,
            inputs=dict(quote.inputs_json),
            file_ids=list(quote.file_ids or ()),
            principal=principal,
            session=session,
            action=action,
        )
        if invalid_outcome is not None or validated is None:
            await idem_repo.release_pending(session, tenant_id=principal.tenant_id, record_id=claimed_id)
            assert invalid_outcome is not None
            return invalid_outcome

        run_id = f"run-{uuid4().hex[:16]}"
        appeal_hours = self._cfg.mcp_appeal_window_hours
        outbox_id: UUID | None = None
        owned_project_id: UUID | None = None
        target_project_id: UUID | None = None
        initial_status = "queued"
        appeal_deadline: datetime | None = None
        extra_deliverables: dict[str, Any] | None = None

        scene_key: SceneKey | None = validated.get("scene_key")
        if scene_key is not None:
            uploads = await mcp_repo.list_uploads(list(quote.file_ids or ()))
            if uploads:
                await require_verified_uploads(
                    session,
                    tenant_id=principal.tenant_id,
                    upload_ids=[u.direct_upload_id for u in uploads],
                    allowed_purposes=frozenset({"product_image"}),
                )
            output_root, object_store = _build_object_store(self._cfg)
            vp_service = VideoProjectService(
                session,
                output_root=output_root,
                object_store=object_store,
            )
            try:
                created_proj = await vp_service.create(
                    VideoProjectCommand(
                        scene=scene_key,
                        title=validated["title"],
                        brief=validated["brief"],
                        product_id=validated["product_id"],
                        fact_snapshot_id=validated["fact_snapshot_id"],
                        selected_fact_ids=validated["selected_fact_ids"] or None,
                        created_by_user_id=principal.actor_id,
                        context_pointers=validated["context_pointers"],
                    )
                )
            except (
                FactBindingRequired,
                FactSnapshotNotReady,
                FactSnapshotMismatch,
                FactSelectionInvalid,
                SceneBriefInvalid,
            ) as exc:
                await idem_repo.release_pending(
                    session, tenant_id=principal.tenant_id, record_id=claimed_id
                )
                payload, st = _jsonrpc_error(
                    req_id,
                    -32009,
                    str(exc),
                    sage_code="REVIEW_REQUIRED",
                    http_status=409,
                    tool_error=exc.code,
                )
                return McpServiceOutcome(
                    payload=payload,
                    http_status=st,
                    action=action,
                    workflow_slug=quote.workflow_slug,
                    result_label="refused",
                    error_code=exc.code,
                )

            _started_proj, outbox_id = await VideoProjectRunner(session).start_next_with_outbox(
                created_proj.id
            )
            owned_project_id = created_proj.id
        elif quote.workflow_slug == "video-quality-review":
            target_project_id = validated["target_project_id"]
            output_root, object_store = _build_object_store(self._cfg)
            review_svc = _build_review_service(
                session,
                self._cfg,
                output_root=output_root,
                object_store=object_store,
            )
            try:
                review = await review_svc.get(target_project_id)
            except VideoProjectReviewNotFound:
                await idem_repo.release_pending(
                    session, tenant_id=principal.tenant_id, record_id=claimed_id
                )
                payload, st = _jsonrpc_error(
                    req_id,
                    -32004,
                    SOUL_SELLER_MESSAGES["NOT_FOUND"],
                    sage_code="NOT_FOUND",
                    http_status=404,
                )
                return McpServiceOutcome(
                    payload=payload,
                    http_status=st,
                    action=action,
                    workflow_slug=quote.workflow_slug,
                    result_label="failed",
                    error_code="NOT_FOUND",
                )
            initial_status = "awaiting_acceptance" if review.verdict != "fail" else "failed"
            appeal_deadline = now + timedelta(hours=appeal_hours)
            extra_deliverables = {
                "workflow": quote.workflow_slug,
                "verdict": review.verdict,
                "checks": [{"key": c.key, "status": c.status} for c in review.checks],
            }
        else:
            # script-fact-validation
            gate = validate_exempt_text_output(
                step_key=StepKey.SCRIPTS,
                data={"voiceover": str(validated["script_text"])},
            )
            initial_status = "awaiting_acceptance"
            appeal_deadline = now + timedelta(hours=appeal_hours)
            extra_deliverables = {
                "workflow": quote.workflow_slug,
                "passed": gate.passed,
                "findings": [
                    {"rule_id": f.rule_id, "reason": f.message, "snippet": f.offending_text}
                    for f in gate.findings
                ],
            }

        if principal.key_id is not None and quote.estimated_credits > 0:
            await mcp_repo.reserve_key_monthly_usage(
                key_id=principal.key_id,
                utc_month=utc_month,
                credits=quote.estimated_credits,
                now=now,
            )

        quote.consumed_by_run_id = run_id
        quote.consumed_at = now
        run_rec = McpRunRecord(
            run_id=run_id,
            tenant_id=principal.tenant_id,
            quote_id=quote.quote_id,
            workflow_slug=quote.workflow_slug,
            owned_project_id=owned_project_id,
            target_project_id=target_project_id,
            initiator_actor_id=principal.actor_id,
            key_id=principal.key_id,
            credential_path=principal.credential_path,
            status=initial_status,
            credit_ceiling=quote.credit_ceiling,
            sell_price_card_version=quote.sell_price_card_version,
            provisional=quote.provisional,
            appeal_window_hours=appeal_hours,
            appeal_deadline=appeal_deadline,
            accepted_at=None,
            accepted_by_actor_id=None,
            context_pointers=validated["context_pointers"],
            created_at=now,
            updated_at=now,
        )
        await mcp_repo.add_run(run_rec)

        stored_payload = _serialize_run_record(
            run_rec,
            deliverables=extra_deliverables,
            credits_charged=0,
        )
        assert_safe_projection_value(
            stored_payload,
            message="MCP idempotency response_payload contains sensitive value",
        )
        await idem_repo.mark_completed(
            session,
            tenant_id=principal.tenant_id,
            record_id=claimed_id,
            run_id=run_id,
            response_payload=stored_payload,
            now=now,
        )

        response_payload = dict(stored_payload)
        response_payload["idempotent_replay"] = False
        payload, st = _jsonrpc_result(req_id, _tool_payload(response_payload))
        return McpServiceOutcome(
            payload=payload,
            http_status=st,
            action=action,
            workflow_slug=quote.workflow_slug,
            run_id=run_id,
            outbox_id=outbox_id,
        )

    async def compute_effective_balance_credits(
        self,
        session: AsyncSession,
        *,
        tenant_id: UUID,
    ) -> tuple[CreditBalanceSnapshot, int, int, int | None]:
        """Delegate effective balance and MCP in-flight hold computation to the ledger repository."""
        ledger_repo = PointsLedgerRepository(session, tenant_id=tenant_id)
        return await ledger_repo.get_effective_balance_breakdown(
            default_limit=self._cfg.local_ledger_default_available_credits
        )

    async def _inspect_project_billing_and_waiver(
        self,
        session: AsyncSession,
        *,
        tenant_id: UUID,
        project_id: UUID,
    ) -> tuple[int, dict[str, Any] | None, bool, bool]:
        """Read-only projection of settled net credits and B4 waiver/freeze states for one project."""
        ledger_repo = PointsLedgerRepository(session, tenant_id=tenant_id)
        entries = await ledger_repo.list_project_entries(project_id)
        waivers = await ledger_repo.list_waivers_for_project(project_id)

        settled_total = sum(int(e.credits) for e in entries if e.entry_type == "settle")
        latest_by_res = {}
        for w in sorted(waivers, key=lambda row: int(row.sequence)):
            latest_by_res[w.original_reservation_id] = w

        latest_rows = list(latest_by_res.values())
        waived_credits = sum(int(w.credits) for w in latest_rows if w.waiver_status == "waived")
        frozen_credits = sum(
            int(w.credits) for w in latest_rows if w.waiver_status == "frozen_daily_cap"
        )
        reinstated_credits = sum(
            int(w.credits) for w in latest_rows if w.waiver_status == "reinstated"
        )
        net_credits_charged = max(0, settled_total - waived_credits - frozen_credits)

        has_waived = any(w.waiver_status == "waived" for w in latest_rows)
        has_frozen = any(w.waiver_status == "frozen_daily_cap" for w in latest_rows)

        waiver_info: dict[str, Any] | None = None
        if latest_rows:
            statuses = {w.waiver_status for w in latest_rows}
            if has_frozen:
                summary_status = "frozen_daily_cap"
            elif has_waived:
                summary_status = "waived"
            else:
                summary_status = "reinstated"
            waiver_info = {
                "status": summary_status,
                "statuses": sorted(statuses),
                "reason_codes": sorted({w.waiver_reason_code for w in latest_rows}),
                "waived_credits": waived_credits,
                "frozen_credits": frozen_credits,
                "reinstated_credits": reinstated_credits,
                "entry_count": len(waivers),
            }
        return net_credits_charged, waiver_info, has_waived, has_frozen

    async def _sync_run_with_project(
        self,
        *,
        run: McpRunRecord,
        principal: McpPrincipal,
        session: AsyncSession,
    ) -> _ProjectSyncOutcome:
        """Project live VideoProject state, human gates, B4 waivers/deliverability, and B5 deliverables."""
        if run.owned_project_id is None:
            return _ProjectSyncOutcome()

        net_credits_charged, waiver_info, has_waived, has_frozen = (
            await self._inspect_project_billing_and_waiver(
                session,
                tenant_id=principal.tenant_id,
                project_id=run.owned_project_id,
            )
        )
        ledger_svc = PointsLedgerService(session, tenant_id=principal.tenant_id)
        blocked_by_waiver = False
        try:
            await ledger_svc.assert_project_artifact_deliverable(run.owned_project_id)
        except ArtifactWaivedNotDeliverableError:
            blocked_by_waiver = True

        proj: VideoProject | None = await VideoProjectRepository(session).get(run.owned_project_id)
        if proj is None:
            return _ProjectSyncOutcome(
                credits_charged=net_credits_charged,
                waiver=waiver_info,
                deliverable_blocked=blocked_by_waiver,
                deliverable_block_code=(
                    ArtifactWaivedNotDeliverableError.code if blocked_by_waiver else None
                ),
            )

        now = self._now()
        if run.status not in {"accepted", "appealing", "cancelled"}:
            if has_frozen and blocked_by_waiver:
                if run.status != "frozen_reconciliation":
                    run.status = "frozen_reconciliation"
                    run.updated_at = now
                    await session.flush()
            elif has_waived and blocked_by_waiver:
                if run.status != "waived":
                    run.status = "waived"
                    run.updated_at = now
                    await session.flush()
            elif not blocked_by_waiver and run.status == "frozen_reconciliation":
                run.status = (
                    "awaiting_acceptance"
                    if proj.status is VideoProjectStatus.COMPLETED
                    else "running"
                )
                run.updated_at = now
                await session.flush()

        if proj.cancelled_at is not None or proj.status is VideoProjectStatus.CANCELLED:
            if run.status not in {"cancelled", "waived", "frozen_reconciliation"}:
                run.status = "cancelled"
                run.updated_at = now
            return _ProjectSyncOutcome(
                credits_charged=net_credits_charged,
                waiver=waiver_info,
                deliverable_blocked=blocked_by_waiver,
                deliverable_block_code=(
                    ArtifactWaivedNotDeliverableError.code if blocked_by_waiver else None
                ),
            )

        if proj.status is VideoProjectStatus.AWAITING_APPROVAL:
            if run.status in {"queued", "running", "waiting_user"}:
                run.status = "waiting_user"
                run.updated_at = now
            step = proj.current_step
            gate_key = step.gate_after.value if step and step.gate_after else "unknown"
            step_key = step.key.value if step else "unknown"
            return _ProjectSyncOutcome(
                pending_gate={"gate_key": gate_key, "step": step_key},
                web_action_url=_web_project_url(self._cfg, proj.id),
                credits_charged=net_credits_charged,
                waiver=waiver_info,
                deliverable_blocked=blocked_by_waiver,
                deliverable_block_code=(
                    ArtifactWaivedNotDeliverableError.code if blocked_by_waiver else None
                ),
            )

        if proj.status is VideoProjectStatus.FAILED:
            if run.status not in {"failed", "waived", "frozen_reconciliation", "cancelled"}:
                run.status = "failed"
                run.updated_at = now
            return _ProjectSyncOutcome(
                credits_charged=net_credits_charged,
                waiver=waiver_info,
                deliverable_blocked=blocked_by_waiver,
                deliverable_block_code=(
                    ArtifactWaivedNotDeliverableError.code if blocked_by_waiver else None
                ),
            )

        if proj.status is VideoProjectStatus.RUNNING or proj.status is VideoProjectStatus.DRAFT:
            if run.status == "waiting_user":
                run.status = "running"
                run.updated_at = now
            return _ProjectSyncOutcome(
                credits_charged=net_credits_charged,
                waiver=waiver_info,
                deliverable_blocked=blocked_by_waiver,
                deliverable_block_code=(
                    ArtifactWaivedNotDeliverableError.code if blocked_by_waiver else None
                ),
            )

        # COMPLETED: Single authoritative deliverability gate MUST pass before minting download URLs.
        if blocked_by_waiver or run.status in {"waived", "frozen_reconciliation"}:
            return _ProjectSyncOutcome(
                credits_charged=net_credits_charged,
                waiver=waiver_info,
                deliverable_blocked=True,
                deliverable_block_code=ArtifactWaivedNotDeliverableError.code,
            )

        output_root, object_store = _build_object_store(self._cfg)
        review_svc = VideoProjectReviewService(
            session,
            output_root=output_root,
            thresholds=ReviewThresholds(
                max_duration_deviation_seconds=self._cfg.review_max_duration_deviation_seconds,
                warn_silence_ratio=self._cfg.review_warn_silence_ratio,
                max_silence_ratio=self._cfg.review_max_silence_ratio,
                max_peak_db=self._cfg.review_max_peak_db,
                max_black_seconds=self._cfg.review_max_black_seconds,
                min_subtitle_cues=self._cfg.review_min_subtitle_cues,
            ),
            contact_sheet=_NoopContactSheet(),  # avoid requiring ffmpeg on read-only status polls
            object_store=object_store,
        )
        env_svc = DeliveryEnvelopeService(
            session,
            output_root=output_root,
            review_service=review_svc,
            object_store=object_store,
            tenant_id=principal.tenant_id,
        )
        try:
            await ledger_svc.assert_project_artifact_deliverable(proj.id)
            envelope, _artifact_path = await env_svc.get_verified_latest(proj.id)
        except ArtifactWaivedNotDeliverableError:
            return _ProjectSyncOutcome(
                credits_charged=net_credits_charged,
                waiver=waiver_info,
                deliverable_blocked=True,
                deliverable_block_code=ArtifactWaivedNotDeliverableError.code,
            )
        except (DeliveryEnvelopeNotReady, DeliveryContentHashMismatch, VideoProjectReviewNotFound):
            return _ProjectSyncOutcome(
                credits_charged=net_credits_charged,
                waiver=waiver_info,
            )

        if run.status in {"queued", "running", "waiting_user"}:
            run.status = "awaiting_acceptance"
            if run.appeal_deadline is None:
                run.appeal_deadline = now + timedelta(hours=int(run.appeal_window_hours))
            run.updated_at = now
            await session.flush()

        video_tok = sign_deliverable_token(
            self._cfg,
            tenant_id=principal.tenant_id,
            key_id=principal.key_id,
            actor_id=principal.actor_id,
            run_id=run.run_id,
            project_id=proj.id,
            artifact_id=envelope.artifact_id,
            file_kind="video",
            content_hash=envelope.content_hash,
        )
        bundle_tok = sign_deliverable_token(
            self._cfg,
            tenant_id=principal.tenant_id,
            key_id=principal.key_id,
            actor_id=principal.actor_id,
            run_id=run.run_id,
            project_id=proj.id,
            artifact_id=envelope.artifact_id,
            file_kind="sagepack",
            content_hash=envelope.content_hash,
        )
        dl_exp = now + timedelta(seconds=self._cfg.mcp_download_url_ttl_seconds)
        deliverables = {
            **envelope.to_public_dict(),
            "video_download_url": f"/mcp/v1/deliverables/{video_tok}",
            "bundle_download_url": f"/mcp/v1/deliverables/{bundle_tok}",
            "download_expires_at": dl_exp.isoformat(),
        }
        assert_safe_projection_value(
            deliverables,
            message="MCP deliverable projection contains sensitive path or presigned URL",
        )
        return _ProjectSyncOutcome(
            deliverables=deliverables,
            credits_charged=net_credits_charged,
            waiver=waiver_info,
        )

    async def _tool_get_run(
        self,
        req_id: Any,
        args: dict[str, Any],
        *,
        principal: McpPrincipal,
        session: AsyncSession,
        action: str,
    ) -> McpServiceOutcome:
        run_id = args.get("run_id")
        if not isinstance(run_id, str) or not run_id:
            payload, st = _jsonrpc_error(
                req_id, -32602, "run_id is required.", sage_code="INPUT_INVALID", http_status=400
            )
            return McpServiceOutcome(
                payload=payload, http_status=st, action=action, result_label="failed", error_code="INPUT_INVALID"
            )
        repo = McpQuoteRunRepository(session, tenant_id=principal.tenant_id)
        run = await repo.get_run(run_id)
        if run is None:
            payload, st = _jsonrpc_error(
                req_id,
                -32004,
                SOUL_SELLER_MESSAGES["RUN_NOT_FOUND"],
                sage_code="RUN_NOT_FOUND",
                http_status=404,
            )
            return McpServiceOutcome(
                payload=payload,
                http_status=st,
                action=action,
                run_id=run_id,
                result_label="failed",
                error_code="RUN_NOT_FOUND",
            )
        sync = await self._sync_run_with_project(
            run=run, principal=principal, session=session
        )
        appeal = await McpAppealRepository(session, tenant_id=principal.tenant_id).get_for_run(run_id)
        data = _serialize_run_record(
            run,
            appeal=appeal,
            pending_gate=sync.pending_gate,
            web_action_url=sync.web_action_url,
            deliverables=sync.deliverables,
            credits_charged=sync.credits_charged,
            waiver=sync.waiver,
            deliverable_blocked=sync.deliverable_blocked,
            deliverable_block_code=sync.deliverable_block_code,
        )
        payload, st = _jsonrpc_result(req_id, _tool_payload(data))
        return McpServiceOutcome(
            payload=payload,
            http_status=st,
            action=action,
            workflow_slug=run.workflow_slug,
            run_id=run.run_id,
        )

    async def _tool_accept(
        self,
        req_id: Any,
        args: dict[str, Any],
        *,
        principal: McpPrincipal,
        session: AsyncSession,
        action: str,
    ) -> McpServiceOutcome:
        run_id = args.get("run_id")
        if not isinstance(run_id, str) or not run_id:
            payload, st = _jsonrpc_error(
                req_id, -32602, "run_id is required.", sage_code="INPUT_INVALID", http_status=400
            )
            return McpServiceOutcome(
                payload=payload, http_status=st, action=action, result_label="failed", error_code="INPUT_INVALID"
            )
        repo = McpQuoteRunRepository(session, tenant_id=principal.tenant_id)
        run = await repo.get_run(run_id, for_update=True)
        if run is None:
            payload, st = _jsonrpc_error(
                req_id,
                -32004,
                SOUL_SELLER_MESSAGES["RUN_NOT_FOUND"],
                sage_code="RUN_NOT_FOUND",
                http_status=404,
            )
            return McpServiceOutcome(
                payload=payload,
                http_status=st,
                action=action,
                run_id=run_id,
                result_label="failed",
                error_code="RUN_NOT_FOUND",
            )
        sync = await self._sync_run_with_project(run=run, principal=principal, session=session)
        appeal = await McpAppealRepository(session, tenant_id=principal.tenant_id).get_for_run(run_id)
        if appeal is not None and appeal.status == "open":
            payload, st = _jsonrpc_error(
                req_id,
                -32009,
                SOUL_SELLER_MESSAGES["APPEAL_OPEN"],
                sage_code="APPEAL_OPEN",
                http_status=409,
            )
            return McpServiceOutcome(
                payload=payload,
                http_status=st,
                action=action,
                workflow_slug=run.workflow_slug,
                run_id=run_id,
                result_label="refused",
                error_code="APPEAL_OPEN",
            )
        if run.status in {"queued", "running", "waiting_user"}:
            payload, st = _jsonrpc_error(
                req_id,
                -32009,
                "运行尚未进入可验收状态，请等待生成与质检完成。",
                sage_code="RUN_NOT_RETRYABLE",
                http_status=409,
                tool_error="RUN_NOT_COMPLETED",
            )
            return McpServiceOutcome(
                payload=payload,
                http_status=st,
                action=action,
                workflow_slug=run.workflow_slug,
                run_id=run_id,
                result_label="refused",
                error_code="RUN_NOT_COMPLETED",
            )
        if run.status in {"waived", "frozen_reconciliation", "failed", "cancelled"}:
            payload, st = _jsonrpc_error(
                req_id,
                -32009,
                SOUL_SELLER_MESSAGES["RUN_FINISHED"],
                sage_code="RUN_FINISHED",
                http_status=409,
            )
            return McpServiceOutcome(
                payload=payload,
                http_status=st,
                action=action,
                workflow_slug=run.workflow_slug,
                run_id=run_id,
                result_label="refused",
                error_code="RUN_FINISHED",
            )
        if run.initiator_actor_id == principal.actor_id:
            payload, st = _jsonrpc_error(
                req_id,
                -32009,
                SOUL_SELLER_MESSAGES["INDEPENDENT_RECIPIENT_REQUIRED"],
                sage_code="INDEPENDENT_RECIPIENT_REQUIRED",
                http_status=409,
            )
            return McpServiceOutcome(
                payload=payload,
                http_status=st,
                action=action,
                workflow_slug=run.workflow_slug,
                run_id=run_id,
                result_label="refused",
                error_code="INDEPENDENT_RECIPIENT_REQUIRED",
            )

        now = self._now()
        if run.status != "accepted":
            run.status = "accepted"
            run.accepted_at = now
            run.accepted_by_actor_id = principal.actor_id
            run.updated_at = now
            if run.owned_project_id is not None:
                output_root, object_store = _build_object_store(self._cfg)
                review_svc = _build_review_service(
                    session, self._cfg, output_root=output_root, object_store=object_store
                )
                try:
                    await review_svc.record_human_review(
                        run.owned_project_id,
                        reviewer=principal.actor_id,
                        decision="pass",
                        notes="Accepted via MCP sage_accept",
                    )
                except (
                    VideoProjectReviewNotFound,
                    ReviewGateBlocked,
                    SeparationOfDutiesViolation,
                ):
                    pass
            await session.flush()

        payload, st = _jsonrpc_result(
            req_id,
            _tool_payload(
                _serialize_run_record(
                    run,
                    appeal=appeal,
                    credits_charged=sync.credits_charged,
                    waiver=sync.waiver,
                    deliverable_blocked=sync.deliverable_blocked,
                    deliverable_block_code=sync.deliverable_block_code,
                )
            ),
        )
        return McpServiceOutcome(
            payload=payload,
            http_status=st,
            action=action,
            workflow_slug=run.workflow_slug,
            run_id=run_id,
        )

    async def _tool_appeal(
        self,
        req_id: Any,
        args: dict[str, Any],
        *,
        principal: McpPrincipal,
        session: AsyncSession,
        action: str,
    ) -> McpServiceOutcome:
        run_id = args.get("run_id")
        reason = args.get("reason")
        file_ids = args.get("file_ids") or []
        units = args.get("units") or []
        item = args.get("item")
        if not isinstance(run_id, str) or not isinstance(reason, str) or not reason.strip():
            payload, st = _jsonrpc_error(
                req_id,
                -32602,
                "run_id and reason are required.",
                sage_code="INPUT_INVALID",
                http_status=400,
            )
            return McpServiceOutcome(
                payload=payload, http_status=st, action=action, result_label="failed", error_code="INPUT_INVALID"
            )
        if not isinstance(file_ids, list) or len(file_ids) > MAX_APPEAL_FILES:
            payload, st = _jsonrpc_error(
                req_id,
                -32602,
                "Appeal supports at most 5 attached images.",
                sage_code="INPUT_INVALID",
                http_status=400,
            )
            return McpServiceOutcome(
                payload=payload,
                http_status=st,
                action=action,
                run_id=run_id,
                result_label="failed",
                error_code="INPUT_INVALID",
            )
        repo = McpQuoteRunRepository(session, tenant_id=principal.tenant_id)
        normalized_fids: list[str] = []
        for fid in file_ids:
            if not isinstance(fid, str):
                payload, st = _jsonrpc_error(
                    req_id, -32602, "Invalid file_id.", sage_code="INPUT_INVALID", http_status=400
                )
                return McpServiceOutcome(
                    payload=payload,
                    http_status=st,
                    action=action,
                    run_id=run_id,
                    result_label="failed",
                    error_code="INPUT_INVALID",
                )
            normalized_fids.append(fid)

        uploads = await repo.list_uploads(normalized_fids)
        by_fid = {u.file_id: u for u in uploads}
        for fid in normalized_fids:
            stored = by_fid.get(fid)
            if stored is None or stored.purpose != "appeal":
                payload, st = _jsonrpc_error(
                    req_id, -32004, "Appeal file not found.", sage_code="NOT_FOUND", http_status=404
                )
                return McpServiceOutcome(
                    payload=payload,
                    http_status=st,
                    action=action,
                    run_id=run_id,
                    result_label="failed",
                    error_code="NOT_FOUND",
                )
            if stored.size_bytes > MAX_APPEAL_IMAGE_BYTES:
                payload, st = _jsonrpc_error(
                    req_id,
                    -32013,
                    "Appeal image must not exceed 5 MB.",
                    sage_code="desktop-request-too-large",
                    http_status=413,
                )
                return McpServiceOutcome(
                    payload=payload,
                    http_status=st,
                    action=action,
                    run_id=run_id,
                    result_label="refused",
                    error_code="desktop-request-too-large",
                )

        run = await repo.get_run(run_id, for_update=True)
        if run is None:
            payload, st = _jsonrpc_error(
                req_id,
                -32004,
                SOUL_SELLER_MESSAGES["RUN_NOT_FOUND"],
                sage_code="RUN_NOT_FOUND",
                http_status=404,
            )
            return McpServiceOutcome(
                payload=payload,
                http_status=st,
                action=action,
                run_id=run_id,
                result_label="failed",
                error_code="RUN_NOT_FOUND",
            )
        await self._sync_run_with_project(run=run, principal=principal, session=session)

        appeal_repo = McpAppealRepository(session, tenant_id=principal.tenant_id)
        existing = await appeal_repo.get_for_run(run_id, for_update=True)
        if existing is not None:
            code = "APPEAL_DECIDED" if existing.status != "open" else "APPEAL_EXISTS"
            payload, st = _jsonrpc_error(
                req_id,
                -32009,
                SOUL_SELLER_MESSAGES[code],
                sage_code=code,
                http_status=409,
            )
            return McpServiceOutcome(
                payload=payload,
                http_status=st,
                action=action,
                workflow_slug=run.workflow_slug,
                run_id=run_id,
                result_label="refused",
                error_code=code,
            )

        if run.status == "accepted":
            payload, st = _jsonrpc_error(
                req_id,
                -32009,
                SOUL_SELLER_MESSAGES["APPEAL_DECIDED"],
                sage_code="APPEAL_DECIDED",
                http_status=409,
            )
            return McpServiceOutcome(
                payload=payload,
                http_status=st,
                action=action,
                workflow_slug=run.workflow_slug,
                run_id=run_id,
                result_label="refused",
                error_code="APPEAL_DECIDED",
            )

        now = self._now()
        if run.appeal_deadline is None or now > run.appeal_deadline:
            payload, st = _jsonrpc_error(
                req_id,
                -32009,
                SOUL_SELLER_MESSAGES["APPEAL_WINDOW_CLOSED"],
                sage_code="APPEAL_WINDOW_CLOSED",
                http_status=409,
            )
            return McpServiceOutcome(
                payload=payload,
                http_status=st,
                action=action,
                workflow_slug=run.workflow_slug,
                run_id=run_id,
                result_label="refused",
                error_code="APPEAL_WINDOW_CLOSED",
            )

        appeal_rec = McpAppealRecord(
            appeal_id=f"appeal-{uuid4().hex[:16]}",
            tenant_id=principal.tenant_id,
            run_id=run.run_id,
            appellant_actor_id=principal.actor_id,
            reason=reason.strip(),
            units=[str(u) for u in units] if isinstance(units, list) else [],
            item=str(item) if isinstance(item, str) else None,
            file_ids=normalized_fids,
            status="open",
            created_at=now,
            updated_at=now,
        )
        await appeal_repo.add_appeal(appeal_rec)
        run.status = "appealing"
        run.updated_at = now
        await session.flush()

        payload, st = _jsonrpc_result(
            req_id,
            _tool_payload(
                {
                    "appeal_id": appeal_rec.appeal_id,
                    "run_id": run.run_id,
                    "status": appeal_rec.status,
                    "created_at": appeal_rec.created_at.isoformat(),
                }
            ),
        )
        return McpServiceOutcome(
            payload=payload,
            http_status=st,
            action=action,
            workflow_slug=run.workflow_slug,
            run_id=run.run_id,
        )

    async def _tool_balance(
        self,
        req_id: Any,
        *,
        principal: McpPrincipal,
        session: AsyncSession,
        action: str,
    ) -> McpServiceOutcome:
        limits = self._cfg.video_project_budget_limits()
        repo = McpQuoteRunRepository(session, tenant_id=principal.tenant_id)
        now = self._now()
        key_used = 0
        if principal.key_id is not None:
            key_used = await repo.get_key_monthly_usage(principal.key_id, utc_month_string(now))
        bal, in_flight_hold, effective_available, synthetic_limit = (
            await self.compute_effective_balance_credits(session, tenant_id=principal.tenant_id)
        )
        account_budget = (
            synthetic_limit
            if synthetic_limit is not None
            else self._cfg.local_ledger_default_available_credits
        )
        payload, st = _jsonrpc_result(
            req_id,
            _tool_payload(
                {
                    "available_credits": effective_available,
                    "ledger_available_credits": int(bal.available_credits),
                    "reserved_credits": int(bal.reserved_credits),
                    "reconciling_credits": int(bal.reconciling_credits),
                    "in_flight_hold_credits": in_flight_hold,
                    "account_monthly_budget": account_budget,
                    "key_monthly_budget": principal.key_monthly_budget,
                    "key_monthly_used": key_used,
                    "single_run_cap": principal.single_run_cap,
                    "project_limits": {
                        "max_images": limits.max_images,
                        "max_video_seconds": limits.max_video_seconds,
                        "max_tts_characters": limits.max_tts_characters,
                        "max_paid_submits": limits.max_paid_submits,
                    },
                }
            ),
        )
        return McpServiceOutcome(payload=payload, http_status=st, action=action)
