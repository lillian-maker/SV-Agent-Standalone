"""JSON-RPC 2.0 handler for `/mcp/v1` aligned with `sage-mcp-tools-v1`."""

from __future__ import annotations

import base64
import binascii
import hashlib
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.mcp_idempotency_repository import McpIdempotencyRepository
from app.domain.common.safe_projection import assert_safe_projection_value
from app.domain.sage_contracts.error_codes import SOUL_SELLER_MESSAGES
from app.settings import Settings

from .registry import MCP_TOOLS_BY_NAME, list_public_mcp_tools
from .store import (
    IDEMPOTENCY_WINDOW,
    MAX_SINGLE_RUN_CREDIT_CAP,
    McpEdgeStore,
    StoredAppeal,
    StoredRun,
)
from .workflows import WORKFLOW_BY_SLUG, WORKFLOW_CATALOG

MAX_INPUT_IMAGE_BYTES = 20 * 1024 * 1024  # strictly < 20 MB per contract
MAX_APPEAL_IMAGE_BYTES = 5 * 1024 * 1024  # <= 5 MB per contract
MAX_APPEAL_FILES = 5
MAX_QUOTE_FILES = 20

_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_JPEG_MAGIC = b"\xff\xd8\xff"


@dataclass(frozen=True, slots=True)
class McpPrincipal:
    actor_id: str
    tenant_id: UUID
    scopes: frozenset[str]
    read_only_cap: bool = False
    monthly_credit_budget: int = 1000
    available_credits: int = 1000
    key_monthly_budget: int = 500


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
) -> tuple[dict[str, Any], int]:
    data: dict[str, Any] = {"sage_code": sage_code, "http_status": http_status}
    if tool_error is not None:
        data["tool_error"] = tool_error
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": rpc_code, "message": message, "data": data},
    }, http_status


def _tool_payload(data: dict[str, Any]) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": ""}], "structuredContent": data, "isError": False}


def _serialize_run(run: StoredRun) -> dict[str, Any]:
    appeal_data: dict[str, Any] | None = None
    if run.appeal is not None:
        appeal_data = {
            "appeal_id": run.appeal.appeal_id,
            "status": run.appeal.status,
            "reason": run.appeal.reason,
            "created_at": run.appeal.created_at.isoformat(),
        }
    return {
        "run_id": run.run_id,
        "quote_id": run.quote_id,
        "workflow": run.workflow,
        "status": run.status,
        "credits_charged": run.credits_charged,
        "deliverables": run.deliverables,
        "accepted": run.accepted,
        "appeal_deadline": run.appeal_deadline.isoformat(),
        "appeal": appeal_data,
    }


class McpService:
    def __init__(self, store: McpEdgeStore, cfg: Settings) -> None:
        self._store = store
        self._cfg = cfg

    async def handle_request(
        self,
        body: Any,
        *,
        principal: McpPrincipal,
        session: AsyncSession | None = None,
    ) -> tuple[dict[str, Any], int]:
        if not isinstance(body, dict) or body.get("jsonrpc") != "2.0":
            return _jsonrpc_error(
                None,
                -32600,
                "Invalid JSON-RPC 2.0 request.",
                sage_code="INVALID_REQUEST",
                http_status=400,
            )
        req_id = body.get("id")
        method = body.get("method")
        params = body.get("params") if body.get("params") is not None else {}
        if not isinstance(method, str) or not isinstance(params, dict):
            return _jsonrpc_error(
                req_id,
                -32600,
                "Invalid JSON-RPC method or params.",
                sage_code="INVALID_REQUEST",
                http_status=400,
            )

        if method == "initialize":
            return _jsonrpc_result(
                req_id,
                {
                    "protocolVersion": "2025-03-26",
                    "serverInfo": {"name": "product-video-workbench-mcp", "version": "1.4.0"},
                    "capabilities": {"tools": {"listChanged": False}},
                },
            )

        if method == "tools/list":
            return _jsonrpc_result(
                req_id,
                {"tools": list_public_mcp_tools(include_stubs=False)},
            )

        if method == "tools/call":
            tool_name = params.get("name")
            arguments = params.get("arguments")
            if not isinstance(tool_name, str) or tool_name not in MCP_TOOLS_BY_NAME:
                return _jsonrpc_error(
                    req_id,
                    -32601,
                    f"Unknown MCP tool: {tool_name!r}",
                    sage_code="NOT_FOUND",
                    http_status=404,
                )
            if arguments is None:
                arguments = {}
            if not isinstance(arguments, dict):
                return _jsonrpc_error(
                    req_id,
                    -32602,
                    "Tool arguments must be an object.",
                    sage_code="INVALID_REQUEST",
                    http_status=400,
                )
            return await self._call_tool(
                req_id,
                tool_name,
                arguments,
                principal=principal,
                session=session,
            )

        return _jsonrpc_error(
            req_id,
            -32601,
            f"Method not found: {method}",
            sage_code="METHOD_NOT_ALLOWED",
            http_status=404,
        )

    async def _call_tool(
        self,
        req_id: Any,
        name: str,
        args: dict[str, Any],
        *,
        principal: McpPrincipal,
        session: AsyncSession | None,
    ) -> tuple[dict[str, Any], int]:
        spec = MCP_TOOLS_BY_NAME[name]
        if principal.read_only_cap and not spec["read_only"]:
            return _jsonrpc_error(
                req_id,
                -32003,
                SOUL_SELLER_MESSAGES["PERMISSION_TIER_EXCEEDS_STORE_BOUNDARY"],
                sage_code="PERMISSION_TIER_EXCEEDS_STORE_BOUNDARY",
                http_status=403,
            )

        if name == "sage_provide_input":
            return _jsonrpc_error(
                req_id,
                -32000,
                "ToolError('INPUT_NOT_NEEDED'): this workflow step does not accept extra input.",
                sage_code="INVALID_REQUEST",
                http_status=409,
                tool_error="INPUT_NOT_NEEDED",
            )

        if name == "sage_search":
            return self._tool_search(req_id, args)
        if name == "sage_describe":
            return self._tool_describe(req_id, args)
        if name == "sage_upload":
            return self._tool_upload(req_id, args, principal=principal)
        if name == "sage_quote":
            return self._tool_quote(req_id, args, principal=principal)
        if name == "sage_run":
            return await self._tool_run(req_id, args, principal=principal, session=session)
        if name == "sage_get_run":
            return self._tool_get_run(req_id, args, principal=principal)
        if name == "sage_accept":
            return self._tool_accept(req_id, args, principal=principal)
        if name == "sage_appeal":
            return self._tool_appeal(req_id, args, principal=principal)
        if name == "sage_balance":
            return self._tool_balance(req_id, principal=principal)
        if name == "sage_ad_diagnosis":
            return self._tool_ad_diagnosis(req_id, args)

        return _jsonrpc_error(
            req_id,
            -32601,
            f"Unsupported tool: {name}",
            sage_code="NOT_FOUND",
            http_status=404,
        )

    def _tool_search(self, req_id: Any, args: dict[str, Any]) -> tuple[dict[str, Any], int]:
        query = str(args.get("query") or "").strip().lower()
        scene = str(args.get("scene") or "").strip().lower()
        lang = str(args.get("lang") or "zh")
        items = []
        for wf in WORKFLOW_CATALOG:
            if scene and wf["scene"] != scene:
                continue
            haystack = f"{wf['slug']} {wf['name_zh']} {wf['name_en']} {wf['scene']}".lower()
            if query and query not in haystack:
                continue
            items.append(
                {
                    "slug": wf["slug"],
                    "name": wf["name_en"] if lang == "en" else wf["name_zh"],
                    "scene": wf["scene"],
                    "result_unit": wf["result_unit"],
                    "unit_credits": wf["unit_credits"],
                    "status": wf["status"],
                    "available": wf["available"],
                }
            )
        return _jsonrpc_result(req_id, _tool_payload({"workflows": items}))

    def _tool_describe(self, req_id: Any, args: dict[str, Any]) -> tuple[dict[str, Any], int]:
        slug = args.get("workflow")
        if not isinstance(slug, str) or not slug:
            return _jsonrpc_error(
                req_id,
                -32602,
                "workflow is required.",
                sage_code="INPUT_INVALID",
                http_status=400,
            )
        wf = WORKFLOW_BY_SLUG.get(slug)
        if wf is None:
            return _jsonrpc_error(
                req_id,
                -32004,
                f"Workflow not found: {slug}",
                sage_code="WORKFLOW_NOT_FOUND",
                http_status=404,
            )
        return _jsonrpc_result(req_id, _tool_payload(dict(wf)))

    def _tool_upload(
        self,
        req_id: Any,
        args: dict[str, Any],
        *,
        principal: McpPrincipal,
    ) -> tuple[dict[str, Any], int]:
        filename = args.get("filename")
        content_b64 = args.get("content_base64")
        purpose = str(args.get("purpose") or "input")
        if not isinstance(filename, str) or not filename.strip():
            return _jsonrpc_error(
                req_id, -32602, "filename is required.", sage_code="INPUT_INVALID", http_status=400
            )
        if not isinstance(content_b64, str) or not content_b64:
            return _jsonrpc_error(
                req_id,
                -32602,
                "content_base64 is required.",
                sage_code="INPUT_INVALID",
                http_status=400,
            )
        if purpose not in {"input", "appeal"}:
            return _jsonrpc_error(
                req_id,
                -32602,
                "purpose must be 'input' or 'appeal'.",
                sage_code="INPUT_INVALID",
                http_status=400,
            )
        try:
            raw = base64.b64decode(content_b64, validate=True)
        except (binascii.Error, ValueError):
            return _jsonrpc_error(
                req_id,
                -32602,
                "content_base64 is not valid base64.",
                sage_code="INPUT_INVALID",
                http_status=400,
            )
        if purpose == "input" and len(raw) >= MAX_INPUT_IMAGE_BYTES:
            return _jsonrpc_error(
                req_id,
                -32013,
                "Input image must be strictly smaller than 20 MB.",
                sage_code="desktop-request-too-large",
                http_status=413,
            )
        if purpose == "appeal" and len(raw) > MAX_APPEAL_IMAGE_BYTES:
            return _jsonrpc_error(
                req_id,
                -32013,
                "Appeal image must not exceed 5 MB.",
                sage_code="desktop-request-too-large",
                http_status=413,
            )
        mime_type = _detect_image_mime(raw)
        if mime_type is None:
            return _jsonrpc_error(
                req_id,
                -32602,
                "Only png, jpg, and webp images are accepted on /mcp/v1. "
                "Upload videos via POST /api/v1/video-projects/{project_id}/assets.",
                sage_code="INPUT_INVALID",
                http_status=400,
            )
        stored = self._store.save_file(
            tenant_id=principal.tenant_id,
            filename=filename.strip()[:180],
            mime_type=mime_type,
            purpose=purpose,
            size_bytes=len(raw),
            sha256=hashlib.sha256(raw).hexdigest(),
        )
        return _jsonrpc_result(
            req_id,
            _tool_payload(
                {
                    "file_id": stored.file_id,
                    "mime_type": stored.mime_type,
                    "purpose": stored.purpose,
                    "size_bytes": stored.size_bytes,
                    "sha256": stored.sha256,
                }
            ),
        )

    def _tool_quote(
        self,
        req_id: Any,
        args: dict[str, Any],
        *,
        principal: McpPrincipal,
    ) -> tuple[dict[str, Any], int]:
        workflow = args.get("workflow")
        inputs = args.get("inputs")
        file_ids = args.get("file_ids") or []
        if not isinstance(workflow, str) or workflow not in WORKFLOW_BY_SLUG:
            return _jsonrpc_error(
                req_id,
                -32004,
                "Workflow not found.",
                sage_code="WORKFLOW_NOT_FOUND",
                http_status=404,
            )
        if not isinstance(inputs, dict):
            return _jsonrpc_error(
                req_id,
                -32602,
                "inputs must be an object.",
                sage_code="INPUT_INVALID",
                http_status=400,
            )
        if not isinstance(file_ids, list) or len(file_ids) > MAX_QUOTE_FILES:
            return _jsonrpc_error(
                req_id,
                -32602,
                "file_ids must be a list of at most 20 items.",
                sage_code="INPUT_INVALID",
                http_status=400,
            )
        for fid in file_ids:
            if not isinstance(fid, str) or self._store.get_file(
                tenant_id=principal.tenant_id, file_id=fid
            ) is None:
                return _jsonrpc_error(
                    req_id,
                    -32004,
                    f"Referenced file not found: {fid!r}",
                    sage_code="NOT_FOUND",
                    http_status=404,
                )
        wf = WORKFLOW_BY_SLUG[workflow]
        quote = self._store.save_quote(
            tenant_id=principal.tenant_id,
            workflow=workflow,
            inputs=inputs,
            file_ids=[str(f) for f in file_ids],
            estimated_credits=int(wf["unit_credits"]),
        )
        return _jsonrpc_result(
            req_id,
            _tool_payload(
                {
                    "quote_id": quote.quote_id,
                    "workflow": quote.workflow,
                    "estimated_credits": quote.estimated_credits,
                    "credit_ceiling": quote.credit_ceiling,
                    "expires_at": quote.expires_at.isoformat(),
                    "requires_user_confirmation": quote.estimated_credits > 0,
                }
            ),
        )

    async def _tool_run(
        self,
        req_id: Any,
        args: dict[str, Any],
        *,
        principal: McpPrincipal,
        session: AsyncSession | None,
    ) -> tuple[dict[str, Any], int]:
        quote_id = args.get("quote_id")
        idem_key = args.get("idempotency_key")
        if not isinstance(quote_id, str) or not quote_id.strip():
            return _jsonrpc_error(
                req_id, -32602, "quote_id is required.", sage_code="INPUT_INVALID", http_status=400
            )
        if not isinstance(idem_key, str) or not idem_key.strip():
            return _jsonrpc_error(
                req_id,
                -32602,
                "idempotency_key is required.",
                sage_code="INPUT_INVALID",
                http_status=400,
            )
        quote_id = quote_id.strip()
        idem_key = idem_key.strip()
        if len(quote_id) > 64:
            return _jsonrpc_error(
                req_id,
                -32602,
                "quote_id must be at most 64 characters.",
                sage_code="INPUT_INVALID",
                http_status=400,
            )
        if len(idem_key.encode("utf-8")) > 255:
            return _jsonrpc_error(
                req_id,
                -32602,
                "idempotency_key must be at most 255 bytes.",
                sage_code="INPUT_INVALID",
                http_status=400,
            )

        if session is not None:
            return await self._tool_run_pg(
                req_id,
                quote_id=quote_id,
                idem_key=idem_key,
                principal=principal,
                session=session,
            )

        existing = self._store.lookup_idempotency(
            tenant_id=principal.tenant_id,
            idempotency_key=idem_key,
        )
        if existing is not None:
            if existing.quote_id != quote_id:
                return _jsonrpc_error(
                    req_id,
                    -32009,
                    SOUL_SELLER_MESSAGES["IDEMPOTENCY_CONFLICT"],
                    sage_code="IDEMPOTENCY_CONFLICT",
                    http_status=409,
                )
            existing_run = self._store.get_run(
                tenant_id=principal.tenant_id,
                run_id=existing.run_id,
            )
            if existing_run is not None:
                payload = _serialize_run(existing_run)
                payload["idempotent_replay"] = True
                return _jsonrpc_result(req_id, _tool_payload(payload))

        quote = self._store.get_quote(tenant_id=principal.tenant_id, quote_id=quote_id)
        if quote is None:
            return _jsonrpc_error(
                req_id,
                -32004,
                "Quote not found.",
                sage_code="QUOTE_NOT_FOUND",
                http_status=404,
            )

        deliverables: dict[str, Any] = {
            "workflow": quote.workflow,
            "mode": "managed_orchestration",
            "db_session_attached": False,
        }
        run = self._store.create_run(
            tenant_id=principal.tenant_id,
            quote=quote,
            idempotency_key=idem_key,
            initiator_actor_id=principal.actor_id,
            status="queued" if quote.estimated_credits > 0 else "succeeded",
            credits_charged=quote.estimated_credits,
            deliverables=deliverables,
        )
        payload = _serialize_run(run)
        payload["idempotent_replay"] = False
        return _jsonrpc_result(req_id, _tool_payload(payload))

    async def _tool_run_pg(
        self,
        req_id: Any,
        *,
        quote_id: str,
        idem_key: str,
        principal: McpPrincipal,
        session: AsyncSession,
    ) -> tuple[dict[str, Any], int]:
        repo = McpIdempotencyRepository()
        now = self._store.now()
        expires_at = now + IDEMPOTENCY_WINDOW

        await repo.delete_expired_key(
            session,
            tenant_id=principal.tenant_id,
            idempotency_key=idem_key,
            now=now,
        )
        existing = await repo.get_by_key(
            session,
            tenant_id=principal.tenant_id,
            idempotency_key=idem_key,
        )
        if existing is not None:
            if existing.quote_id != quote_id:
                return _jsonrpc_error(
                    req_id,
                    -32009,
                    SOUL_SELLER_MESSAGES["IDEMPOTENCY_CONFLICT"],
                    sage_code="IDEMPOTENCY_CONFLICT",
                    http_status=409,
                )
            if existing.status != "completed" or existing.response_payload is None:
                return _jsonrpc_error(
                    req_id,
                    -32009,
                    SOUL_SELLER_MESSAGES["IDEMPOTENCY_CONFLICT"],
                    sage_code="IDEMPOTENCY_CONFLICT",
                    http_status=409,
                )
            replay_payload = dict(existing.response_payload)
            replay_payload["idempotent_replay"] = True
            return _jsonrpc_result(req_id, _tool_payload(replay_payload))

        quote = self._store.get_quote(tenant_id=principal.tenant_id, quote_id=quote_id)
        if quote is None:
            return _jsonrpc_error(
                req_id,
                -32004,
                "Quote not found.",
                sage_code="QUOTE_NOT_FOUND",
                http_status=404,
            )

        claimed_id = await repo.try_claim(
            session,
            tenant_id=principal.tenant_id,
            idempotency_key=idem_key,
            quote_id=quote_id,
            now=now,
            expires_at=expires_at,
        )
        if claimed_id is None:
            # Lost concurrent INSERT ... ON CONFLICT DO NOTHING race: inspect winning row.
            raced = await repo.get_by_key(
                session,
                tenant_id=principal.tenant_id,
                idempotency_key=idem_key,
            )
            if (
                raced is None
                or raced.quote_id != quote_id
                or raced.status != "completed"
                or raced.response_payload is None
            ):
                return _jsonrpc_error(
                    req_id,
                    -32009,
                    SOUL_SELLER_MESSAGES["IDEMPOTENCY_CONFLICT"],
                    sage_code="IDEMPOTENCY_CONFLICT",
                    http_status=409,
                )
            replay_payload = dict(raced.response_payload)
            replay_payload["idempotent_replay"] = True
            return _jsonrpc_result(req_id, _tool_payload(replay_payload))

        try:
            deliverables: dict[str, Any] = {
                "workflow": quote.workflow,
                "mode": "managed_orchestration",
                "db_session_attached": True,
            }
            run = self._store.create_run(
                tenant_id=principal.tenant_id,
                quote=quote,
                idempotency_key=idem_key,
                initiator_actor_id=principal.actor_id,
                status="queued" if quote.estimated_credits > 0 else "succeeded",
                credits_charged=quote.estimated_credits,
                deliverables=deliverables,
            )
            payload = _serialize_run(run)
            assert_safe_projection_value(
                payload,
                message="MCP idempotency response_payload contains sensitive value",
            )
            await repo.mark_completed(
                session,
                tenant_id=principal.tenant_id,
                record_id=claimed_id,
                run_id=run.run_id,
                response_payload=payload,
                now=now,
            )
        except Exception:
            await repo.release_pending(
                session,
                tenant_id=principal.tenant_id,
                record_id=claimed_id,
            )
            raise

        result_payload = dict(payload)
        result_payload["idempotent_replay"] = False
        return _jsonrpc_result(req_id, _tool_payload(result_payload))

    def _tool_get_run(
        self,
        req_id: Any,
        args: dict[str, Any],
        *,
        principal: McpPrincipal,
    ) -> tuple[dict[str, Any], int]:
        run_id = args.get("run_id")
        if not isinstance(run_id, str) or not run_id:
            return _jsonrpc_error(
                req_id, -32602, "run_id is required.", sage_code="INPUT_INVALID", http_status=400
            )
        run = self._store.get_run(tenant_id=principal.tenant_id, run_id=run_id)
        if run is None:
            return _jsonrpc_error(
                req_id,
                -32004,
                SOUL_SELLER_MESSAGES["RUN_NOT_FOUND"],
                sage_code="RUN_NOT_FOUND",
                http_status=404,
            )
        return _jsonrpc_result(req_id, _tool_payload(_serialize_run(run)))

    def _tool_accept(
        self,
        req_id: Any,
        args: dict[str, Any],
        *,
        principal: McpPrincipal,
    ) -> tuple[dict[str, Any], int]:
        run_id = args.get("run_id")
        if not isinstance(run_id, str) or not run_id:
            return _jsonrpc_error(
                req_id, -32602, "run_id is required.", sage_code="INPUT_INVALID", http_status=400
            )
        run = self._store.get_run(tenant_id=principal.tenant_id, run_id=run_id)
        if run is None:
            return _jsonrpc_error(
                req_id,
                -32004,
                SOUL_SELLER_MESSAGES["RUN_NOT_FOUND"],
                sage_code="RUN_NOT_FOUND",
                http_status=404,
            )
        if run.appeal is not None and run.appeal.status == "open":
            return _jsonrpc_error(
                req_id,
                -32009,
                SOUL_SELLER_MESSAGES["APPEAL_OPEN"],
                sage_code="APPEAL_OPEN",
                http_status=409,
            )
        if run.initiator_actor_id == principal.actor_id:
            return _jsonrpc_error(
                req_id,
                -32009,
                SOUL_SELLER_MESSAGES["INDEPENDENT_RECIPIENT_REQUIRED"],
                sage_code="INDEPENDENT_RECIPIENT_REQUIRED",
                http_status=409,
            )
        run.accepted = True
        return _jsonrpc_result(req_id, _tool_payload(_serialize_run(run)))

    def _tool_appeal(
        self,
        req_id: Any,
        args: dict[str, Any],
        *,
        principal: McpPrincipal,
    ) -> tuple[dict[str, Any], int]:
        run_id = args.get("run_id")
        reason = args.get("reason")
        file_ids = args.get("file_ids") or []
        units = args.get("units") or []
        item = args.get("item")
        if not isinstance(run_id, str) or not isinstance(reason, str) or not reason.strip():
            return _jsonrpc_error(
                req_id,
                -32602,
                "run_id and reason are required.",
                sage_code="INPUT_INVALID",
                http_status=400,
            )
        if not isinstance(file_ids, list) or len(file_ids) > MAX_APPEAL_FILES:
            return _jsonrpc_error(
                req_id,
                -32602,
                "Appeal supports at most 5 attached images.",
                sage_code="INPUT_INVALID",
                http_status=400,
            )
        for fid in file_ids:
            if not isinstance(fid, str):
                return _jsonrpc_error(
                    req_id, -32602, "Invalid file_id.", sage_code="INPUT_INVALID", http_status=400
                )
            stored = self._store.get_file(tenant_id=principal.tenant_id, file_id=fid)
            if stored is None:
                return _jsonrpc_error(
                    req_id, -32004, "Appeal file not found.", sage_code="NOT_FOUND", http_status=404
                )
            if stored.size_bytes > MAX_APPEAL_IMAGE_BYTES:
                return _jsonrpc_error(
                    req_id,
                    -32013,
                    "Appeal image must not exceed 5 MB.",
                    sage_code="desktop-request-too-large",
                    http_status=413,
                )
        run = self._store.get_run(tenant_id=principal.tenant_id, run_id=run_id)
        if run is None:
            return _jsonrpc_error(
                req_id,
                -32004,
                SOUL_SELLER_MESSAGES["RUN_NOT_FOUND"],
                sage_code="RUN_NOT_FOUND",
                http_status=404,
            )
        if run.appeal is not None:
            code = "APPEAL_DECIDED" if run.appeal.status == "decided" else "APPEAL_EXISTS"
            return _jsonrpc_error(
                req_id,
                -32009,
                SOUL_SELLER_MESSAGES[code],
                sage_code=code,
                http_status=409,
            )
        if self._store.now() > run.appeal_deadline:
            return _jsonrpc_error(
                req_id,
                -32009,
                SOUL_SELLER_MESSAGES["APPEAL_WINDOW_CLOSED"],
                sage_code="APPEAL_WINDOW_CLOSED",
                http_status=409,
            )
        appeal: StoredAppeal = self._store.create_appeal(
            run=run,
            reason=reason.strip(),
            units=[str(u) for u in units] if isinstance(units, list) else [],
            item=str(item) if isinstance(item, str) else None,
            file_ids=[str(f) for f in file_ids],
        )
        return _jsonrpc_result(
            req_id,
            _tool_payload(
                {
                    "appeal_id": appeal.appeal_id,
                    "run_id": run.run_id,
                    "status": appeal.status,
                    "created_at": appeal.created_at.isoformat(),
                }
            ),
        )

    def _tool_balance(
        self,
        req_id: Any,
        *,
        principal: McpPrincipal,
    ) -> tuple[dict[str, Any], int]:
        limits = self._cfg.video_project_budget_limits()
        return _jsonrpc_result(
            req_id,
            _tool_payload(
                {
                    "available_credits": principal.available_credits,
                    "account_monthly_budget": principal.monthly_credit_budget,
                    "key_monthly_budget": principal.key_monthly_budget,
                    "single_run_cap": MAX_SINGLE_RUN_CREDIT_CAP,
                    "project_limits": {
                        "max_images": limits.max_images,
                        "max_video_seconds": limits.max_video_seconds,
                        "max_tts_characters": limits.max_tts_characters,
                        "max_paid_submits": limits.max_paid_submits,
                    },
                }
            ),
        )

    def _tool_ad_diagnosis(self, req_id: Any, args: dict[str, Any]) -> tuple[dict[str, Any], int]:
        objective = str(args.get("objective") or "")[:500]
        return _jsonrpc_result(
            req_id,
            _tool_payload(
                {
                    "read_only_recommendations_only": True,
                    "mutates_bids_or_budgets": False,
                    "objective": objective,
                    "findings": [],
                    "recommendations": [
                        "请先在视频项目工作流完成脚本事实核验与技术质检后再评估投放表现。"
                    ],
                }
            ),
        )
