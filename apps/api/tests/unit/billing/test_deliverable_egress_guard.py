"""Egress guard test: every file/byte-returning route must declare its waiver delivery gate."""

from __future__ import annotations

import ast
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from fastapi.routing import APIRoute

from app.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[5]
API_ROUTES_ROOT = REPO_ROOT / "apps" / "api" / "app" / "api"

_BINARY_MEDIA_PREFIXES = (
    "video/",
    "audio/",
    "image/",
    "application/zip",
    "application/vnd.sage.sagepack+zip",
    "application/octet-stream",
)


@dataclass(frozen=True, slots=True)
class DeclaredEgressRoute:
    gate: str
    desktop_alias: bool
    gate_file: str


# Explicit inventory of EVERY route (including desktop-aliased /api/v1/* and /mcp/v1/*)
# that returns FileResponse, StreamingResponse, or binary Response(content=...).
# Adding a new file/byte egress route without registering it here MUST fail CI.
DECLARED_FILE_EGRESS_ROUTES: dict[tuple[str, str], DeclaredEgressRoute] = {
    ("GET", "/api/v1/video-projects/{project_id}/artifact"): DeclaredEgressRoute(
        gate="assert_project_artifact_deliverable",
        desktop_alias=True,
        gate_file="apps/api/app/api/routes/video_projects.py",
    ),
    ("GET", "/api/v1/video-projects/{project_id}/review/bundle"): DeclaredEgressRoute(
        gate="assert_project_artifact_deliverable",
        desktop_alias=True,
        gate_file="apps/api/app/api/routes/video_projects.py",
    ),
    ("GET", "/api/v1/video-projects/{project_id}/review/sagepack"): DeclaredEgressRoute(
        gate="assert_project_artifact_deliverable",
        desktop_alias=True,
        gate_file="apps/api/app/api/routes/sagepack.py",
    ),
    ("GET", "/api/v1/video-projects/{project_id}/delivery-bundle"): DeclaredEgressRoute(
        gate="assert_project_artifact_deliverable",
        desktop_alias=True,
        gate_file="apps/api/app/application/delivery_envelopes.py",
    ),
    ("GET", "/api/v1/video-projects/{project_id}/assets/{asset_id}/file"): DeclaredEgressRoute(
        gate="assert_project_asset_deliverable",
        desktop_alias=True,
        gate_file="apps/api/app/api/routes/video_projects.py",
    ),
    ("GET", "/api/v1/media-assets/{asset_id}/file"): DeclaredEgressRoute(
        gate="assert_media_asset_deliverable",
        desktop_alias=True,
        gate_file="apps/api/app/api/routes/media_assets.py",
    ),
    (
        "GET",
        "/api/v1/video-projects/{project_id}/shots/{shot_id}/versions/{version_number}/media/{media_kind}",
    ): DeclaredEgressRoute(
        gate="assert_shot_version_media_deliverable",
        desktop_alias=True,
        gate_file="apps/api/app/api/routes/studio.py",
    ),
    ("GET", "/mcp/v1/deliverables/{download_token}"): DeclaredEgressRoute(
        gate="assert_project_artifact_deliverable",
        desktop_alias=False,
        gate_file="apps/api/app/api/routes/mcp.py",
    ),
    ("GET", "/api/v1/video-projects/motion-references/{filename}"): DeclaredEgressRoute(
        gate="assert_file_not_tenant_waiver_blocked",
        desktop_alias=True,
        gate_file="apps/api/app/api/routes/video_projects.py",
    ),
    ("GET", "/api/v1/video-generations/{generation_id}/artifact"): DeclaredEgressRoute(
        gate="assert_file_not_tenant_waiver_blocked",
        desktop_alias=True,
        gate_file="apps/api/app/api/routes/video_generations.py",
    ),
    ("GET", "/api/v1/uploads/{upload_id}/file"): DeclaredEgressRoute(
        gate="assert_sha256_not_tenant_waiver_blocked",
        desktop_alias=True,
        gate_file="apps/api/app/api/routes/studio_uploads.py",
    ),
    ("POST", "/api/v1/diagnostics/bundle"): DeclaredEgressRoute(
        gate="exempt:diagnostic_bundle_no_media",
        desktop_alias=True,
        gate_file="apps/api/app/api/routes/diagnostics.py",
    ),
    ("GET", "/api/v1/video-projects/{project_id}/events/stream"): DeclaredEgressRoute(
        gate="exempt:sse_event_stream",
        desktop_alias=True,
        gate_file="apps/api/app/api/routes/studio_sse.py",
    ),
    ("GET", "/api/v1/studio/batches/{batch_id}/events/stream"): DeclaredEgressRoute(
        gate="exempt:sse_event_stream",
        desktop_alias=True,
        gate_file="apps/api/app/api/routes/studio_batches.py",
    ),
}


def _func_returns_file_or_bytes(func_node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    ret_ann = func_node.returns
    if ret_ann is not None:
        ann_str = ast.unparse(ret_ann)
        if "FileResponse" in ann_str or "StreamingResponse" in ann_str:
            return True

    for node in ast.walk(func_node):
        if not isinstance(node, ast.Call):
            continue
        func_name: str | None = None
        if isinstance(node.func, ast.Name):
            func_name = node.func.id
        elif isinstance(node.func, ast.Attribute):
            func_name = node.func.attr
        if func_name in {"FileResponse", "StreamingResponse"}:
            return True
        if func_name == "Response":
            kw_map = {kw.arg: kw.value for kw in node.keywords if kw.arg}
            if "content" in kw_map:
                return True
            mt_node = kw_map.get("media_type")
            if (
                isinstance(mt_node, ast.Constant)
                and isinstance(mt_node.value, str)
                and any(mt_node.value.startswith(prefix) for prefix in _BINARY_MEDIA_PREFIXES)
            ):
                return True
    return False


def _iter_api_routes(routes: Iterable[object], prefix: str = "") -> Iterable[tuple[str, APIRoute]]:
    for route in routes:
        original_router = getattr(route, "original_router", None)
        if original_router is not None:
            include_ctx = getattr(route, "include_context", None)
            nested_prefix = prefix + (getattr(include_ctx, "prefix", "") or "")
            yield from _iter_api_routes(original_router.routes, nested_prefix)
            continue
        if isinstance(route, APIRoute):
            yield prefix + route.path, route


def _discover_file_egress_routes() -> set[tuple[str, str]]:
    """Discover all (METHOD, PATH) routes returning FileResponse/StreamingResponse/binary Response."""
    found: set[tuple[str, str]] = set()
    # Map (source_file, func_name) -> bool
    ast_cache: dict[Path, dict[str, ast.FunctionDef | ast.AsyncFunctionDef]] = {}

    app = create_app()
    for full_path, route in _iter_api_routes(app.routes):
        endpoint = route.endpoint
        code_obj = getattr(endpoint, "__code__", None)
        if code_obj is None:
            continue
        src_path = Path(code_obj.co_filename).resolve()
        if src_path not in ast_cache:
            tree = ast.parse(src_path.read_text(encoding="utf-8"), filename=str(src_path))
            ast_cache[src_path] = {
                n.name: n
                for n in ast.walk(tree)
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            }
        func_node = ast_cache[src_path].get(endpoint.__name__)
        if func_node is None:
            continue
        if _func_returns_file_or_bytes(func_node):
            for method in sorted(route.methods or ()):
                if method == "HEAD":
                    continue
                found.add((method, full_path))
    return found


def _validate_manifest(
    discovered: Iterable[tuple[str, str]],
    manifest: dict[tuple[str, str], DeclaredEgressRoute],
) -> None:
    disc_set = set(discovered)
    man_set = set(manifest.keys())
    unregistered = sorted(disc_set - man_set)
    stale = sorted(man_set - disc_set)
    assert not unregistered, (
        f"Unregistered file/byte egress route(s) detected: {unregistered}. "
        "Wire a waiver delivery gate and declare them in DECLARED_FILE_EGRESS_ROUTES."
    )
    assert not stale, f"Stale entries in DECLARED_FILE_EGRESS_ROUTES: {stale}"


def _file_calls_method(file_path: Path, method_name: str, *, handler_name: str | None = None) -> bool:
    tree = ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))
    roots: list[ast.AST]
    if handler_name is not None:
        roots = [
            n
            for n in ast.walk(tree)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == handler_name
        ]
        if not roots:
            return False
    else:
        roots = [tree]
    for root in roots:
        for node in ast.walk(root):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == method_name
            ):
                return True
    return False


def test_all_file_egress_routes_are_declared_and_invoke_waiver_gate() -> None:
    discovered = _discover_file_egress_routes()
    _validate_manifest(discovered, DECLARED_FILE_EGRESS_ROUTES)

    app = create_app()
    endpoint_names: dict[tuple[str, str], tuple[str, str]] = {}
    for full_path, route in _iter_api_routes(app.routes):
        code_obj = getattr(route.endpoint, "__code__", None)
        if code_obj is None:
            continue
        rel = Path(code_obj.co_filename).resolve().relative_to(REPO_ROOT).as_posix()
        for method in route.methods or ():
            if method != "HEAD":
                endpoint_names[(method, full_path)] = (rel, route.endpoint.__name__)

    for key, entry in DECLARED_FILE_EGRESS_ROUTES.items():
        method, path = key
        if entry.desktop_alias:
            assert path.startswith("/api/v1/"), (
                f"{key}: desktop_alias=True only valid for /api/v1/* routes"
            )
        else:
            assert path.startswith("/mcp/v1/"), f"{key}: unexpected non-aliased path"

        gate_path = REPO_ROOT / entry.gate_file
        assert gate_path.is_file(), f"{key}: gate_file does not exist: {entry.gate_file}"
        if entry.gate.startswith("exempt:"):
            continue

        ep_rel, ep_name = endpoint_names[key]
        # If the gate lives directly inside the route file, verify the handler itself calls it.
        check_handler = ep_name if entry.gate_file == ep_rel else None
        assert _file_calls_method(gate_path, entry.gate, handler_name=check_handler), (
            f"{key} declares gate '{entry.gate}' in {entry.gate_file} "
            f"(handler={check_handler}), but no such call was found."
        )


def test_no_unlisted_file_or_streaming_response_in_api_tree() -> None:
    allowed_files = {entry.gate_file for entry in DECLARED_FILE_EGRESS_ROUTES.values()} | {
        "apps/api/app/api/routes/delivery.py",
        "apps/api/app/api/routes/mcp.py",
    }
    violations: list[str] = []
    for py_path in sorted(API_ROUTES_ROOT.rglob("*.py")):
        rel = py_path.relative_to(REPO_ROOT).as_posix()
        tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))
        for node in ast.walk(tree):
            if (
                isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and _func_returns_file_or_bytes(node)
                and rel not in allowed_files
            ):
                violations.append(f"{rel}:{node.lineno}: {node.name}")
    assert not violations, f"Unlisted file/byte response handlers found: {violations}"


def test_egress_guard_rejects_unregistered_route() -> None:
    discovered = set(DECLARED_FILE_EGRESS_ROUTES.keys()) | {("GET", "/api/v1/rogue/file")}
    try:
        _validate_manifest(discovered, DECLARED_FILE_EGRESS_ROUTES)
    except AssertionError as exc:
        assert "/api/v1/rogue/file" in str(exc)
        return
    raise AssertionError("Expected _validate_manifest to reject unregistered route")
