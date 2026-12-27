"""`/mcp/v1` JSON-RPC 2.0 adapter aligned with `sage-mcp-tools-v1` (B6 / AD-5)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .registry import (
        MCP_REGISTRY_DOCUMENT,
        MCP_TOOLS_BY_NAME,
        export_mcp_registry_document,
        list_public_mcp_tools,
    )
    from .service import McpPrincipal, McpService

__all__ = [
    "MCP_REGISTRY_DOCUMENT",
    "MCP_TOOLS_BY_NAME",
    "McpPrincipal",
    "McpService",
    "export_mcp_registry_document",
    "list_public_mcp_tools",
]


def __getattr__(name: str) -> Any:
    if name in {
        "MCP_REGISTRY_DOCUMENT",
        "MCP_TOOLS_BY_NAME",
        "export_mcp_registry_document",
        "list_public_mcp_tools",
    }:
        from . import registry

        return getattr(registry, name)
    if name in {"McpPrincipal", "McpService"}:
        from . import service

        return getattr(service, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
