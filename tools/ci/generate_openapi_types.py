"""Offline FastAPI OpenAPI -> TypeScript declaration generator and drift check.

Exports the FastAPI schema directly via ``create_app().openapi()`` so generation
and CI drift checks work identically even when ``environment="production"`` sets
``openapi_url=None`` and disables HTTP ``/openapi.json``.
"""

from __future__ import annotations

import argparse
import difflib
import json
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
API_DIR = REPO_ROOT / "apps" / "api"
DEFAULT_OUT = REPO_ROOT / "apps" / "web" / "src" / "api" / "generated" / "openapi.ts"
STUDIO_OUT = REPO_ROOT / "apps" / "studio" / "src" / "api" / "generated" / "openapi.ts"
DEFAULT_OUTS: tuple[Path, ...] = (DEFAULT_OUT, STUDIO_OUT)

_IDENT_RE = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]*$")
_REF_PREFIX = "#/components/schemas/"
_HTTP_METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")
_GENERATED_HEADER = (
    "/**\n"
    " * Auto-generated from FastAPI OpenAPI 3.1 schema (offline export).\n"
    " * Do not edit manually. Regenerate with:\n"
    " *   uv run --project apps/api python -m tools.ci.generate_openapi_types\n"
    " */\n"
)


def _ensure_api_on_path() -> None:
    api_str = str(API_DIR)
    if api_str not in sys.path:
        sys.path.insert(0, api_str)


def export_openapi_schema(application: Any | None = None) -> dict[str, Any]:
    """Export the OpenAPI dictionary offline from a FastAPI app instance."""
    if application is None:
        _ensure_api_on_path()
        from app.main import create_app

        application = create_app()
    schema = application.openapi()
    if not isinstance(schema, dict):
        raise TypeError("OpenAPI schema must be a JSON object")
    return schema


def _format_key(name: str) -> str:
    return name if _IDENT_RE.match(name) else json.dumps(name, ensure_ascii=False)


def _format_literal(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return json.dumps(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    return "unknown"


def _dedupe_union(members: Sequence[str]) -> str:
    unique: list[str] = []
    for member in members:
        if member not in unique:
            unique.append(member)
    if not unique:
        return "never"
    if "unknown" in unique:
        return "unknown"
    return " | ".join(unique)


def _schema_to_ts(schema: Any, *, indent: int = 0) -> str:
    """Convert an OpenAPI 3.1 / JSON Schema node into a strict TypeScript type."""
    if not isinstance(schema, Mapping) or not schema:
        return "unknown"

    if "$ref" in schema:
        ref = schema["$ref"]
        if isinstance(ref, str) and ref.startswith(_REF_PREFIX):
            name = ref[len(_REF_PREFIX) :]
            return f'components["schemas"][{json.dumps(name, ensure_ascii=False)}]'
        return "unknown"

    if "const" in schema:
        return _format_literal(schema["const"])

    if "enum" in schema and isinstance(schema["enum"], list):
        return _dedupe_union([_format_literal(item) for item in schema["enum"]])

    if "anyOf" in schema and isinstance(schema["anyOf"], list):
        return _dedupe_union(
            [_schema_to_ts(item, indent=indent) for item in schema["anyOf"]]
        )

    if "oneOf" in schema and isinstance(schema["oneOf"], list):
        return _dedupe_union(
            [_schema_to_ts(item, indent=indent) for item in schema["oneOf"]]
        )

    if "allOf" in schema and isinstance(schema["allOf"], list):
        parts = [_schema_to_ts(item, indent=indent) for item in schema["allOf"]]
        unique_parts = list(dict.fromkeys(parts))
        if not unique_parts:
            return "unknown"
        return " & ".join(unique_parts)

    schema_type = schema.get("type")
    if isinstance(schema_type, list):
        return _dedupe_union(
            [
                _schema_to_ts({**schema, "type": single}, indent=indent)
                for single in schema_type
            ]
        )

    if schema_type == "null":
        return "null"
    if schema_type == "boolean":
        return "boolean"
    if schema_type in {"integer", "number"}:
        return "number"
    if schema_type == "string":
        return "string"

    if schema_type == "array":
        prefix_items = schema.get("prefixItems")
        if isinstance(prefix_items, list) and prefix_items:
            elements = [_schema_to_ts(item, indent=indent) for item in prefix_items]
            return f"[{', '.join(elements)}]"
        items = schema.get("items")
        item_ts = (
            _schema_to_ts(items, indent=indent) if items is not None else "unknown"
        )
        return f"Array<{item_ts}>"

    if (
        schema_type == "object"
        or "properties" in schema
        or "additionalProperties" in schema
    ):
        properties = schema.get("properties")
        additional = schema.get("additionalProperties")
        required_raw = schema.get("required")
        required = set(required_raw) if isinstance(required_raw, list) else set()

        if isinstance(properties, Mapping) and properties:
            pad = " " * (indent + 2)
            close_pad = " " * indent
            lines: list[str] = ["{"]
            for prop_name in sorted(properties.keys()):
                prop_schema = properties[prop_name]
                optional = "" if prop_name in required else "?"
                prop_ts = _schema_to_ts(prop_schema, indent=indent + 2)
                lines.append(f"{pad}{_format_key(prop_name)}{optional}: {prop_ts};")
            if additional is True:
                lines.append(f"{pad}[key: string]: unknown;")
            elif isinstance(additional, Mapping):
                val_ts = _schema_to_ts(additional, indent=indent + 2)
                lines.append(f"{pad}[key: string]: {val_ts};")
            lines.append(f"{close_pad}}}")
            return "\n".join(lines)

        if additional is True:
            return "Record<string, unknown>"
        if isinstance(additional, Mapping):
            val_ts = _schema_to_ts(additional, indent=indent)
            return f"Record<string, {val_ts}>"
        if additional is False:
            return "Record<string, never>"
        return "Record<string, unknown>"

    return "unknown"


def _render_parameters(parameters: Sequence[Mapping[str, Any]], indent: int) -> str:
    grouped: dict[str, list[Mapping[str, Any]]] = {}
    for param in parameters:
        location = param.get("in")
        name = param.get("name")
        if isinstance(location, str) and isinstance(name, str):
            grouped.setdefault(location, []).append(param)
    if not grouped:
        return ""
    pad = " " * indent
    inner = " " * (indent + 2)
    lines: list[str] = [f"{pad}parameters: {{"]
    for location in sorted(grouped.keys()):
        lines.append(f"{inner}{_format_key(location)}: {{")
        for param in sorted(
            grouped[location], key=lambda item: str(item.get("name", ""))
        ):
            name = str(param["name"])
            opt = "" if param.get("required") else "?"
            p_ts = _schema_to_ts(param.get("schema"), indent=indent + 4)
            lines.append(f"{inner}  {_format_key(name)}{opt}: {p_ts};")
        lines.append(f"{inner}}};")
    lines.append(f"{pad}}};")
    return "\n".join(lines)


def _render_content_map(content: Mapping[str, Any], indent: int) -> str:
    pad = " " * indent
    inner = " " * (indent + 2)
    lines: list[str] = [f"{pad}content: {{"]
    for media_type in sorted(content.keys()):
        media_obj = content[media_type]
        if isinstance(media_obj, Mapping) and "schema" in media_obj:
            body_ts = _schema_to_ts(media_obj["schema"], indent=indent + 2)
        else:
            body_ts = "unknown"
        lines.append(f"{inner}{json.dumps(media_type, ensure_ascii=False)}: {body_ts};")
    lines.append(f"{pad}}};")
    return "\n".join(lines)


def _render_operation(operation: Mapping[str, Any], indent: int) -> str:
    pad = " " * indent
    inner = " " * (indent + 2)
    lines: list[str] = ["{"]

    params = operation.get("parameters")
    if isinstance(params, list) and params:
        rendered_params = _render_parameters(params, indent + 2)
        if rendered_params:
            lines.append(rendered_params)

    request_body = operation.get("requestBody")
    if isinstance(request_body, Mapping):
        content = request_body.get("content")
        if isinstance(content, Mapping) and content:
            opt = "" if request_body.get("required") else "?"
            lines.append(f"{inner}requestBody{opt}: {{")
            lines.append(_render_content_map(content, indent + 4))
            lines.append(f"{inner}}};")

    responses = operation.get("responses")
    if isinstance(responses, Mapping) and responses:
        lines.append(f"{inner}responses: {{")
        for status_code in sorted(responses.keys()):
            resp_obj = responses[status_code]
            lines.append(f"{inner}  {_format_key(str(status_code))}: {{")
            if isinstance(resp_obj, Mapping):
                resp_content = resp_obj.get("content")
                if isinstance(resp_content, Mapping) and resp_content:
                    lines.append(_render_content_map(resp_content, indent + 6))
                else:
                    lines.append(f"{inner}    content?: never;")
            else:
                lines.append(f"{inner}    content?: never;")
            lines.append(f"{inner}  }};")
        lines.append(f"{inner}}};")

    lines.append(f"{pad}}}")
    return "\n".join(lines)


def render_openapi_typescript(schema: Mapping[str, Any]) -> str:
    """Render deterministic TypeScript declarations for an OpenAPI schema."""
    components = schema.get("components")
    schemas_raw = components.get("schemas") if isinstance(components, Mapping) else None
    schemas = schemas_raw if isinstance(schemas_raw, Mapping) else {}
    paths_raw = schema.get("paths")
    paths = paths_raw if isinstance(paths_raw, Mapping) else {}

    out: list[str] = [_GENERATED_HEADER]

    out.append("export interface components {")
    out.append("  schemas: {")
    for schema_name in sorted(schemas.keys()):
        schema_ts = _schema_to_ts(schemas[schema_name], indent=4)
        out.append(f"    {_format_key(schema_name)}: {schema_ts};")
    out.append("  };")
    out.append("}")
    out.append("")

    for schema_name in sorted(schemas.keys()):
        if _IDENT_RE.match(schema_name):
            out.append(
                f'export type {schema_name} = components["schemas"][{json.dumps(schema_name, ensure_ascii=False)}];'
            )
    if schemas:
        out.append("")

    out.append("export interface paths {")
    for path_key in sorted(paths.keys()):
        path_item = paths[path_key]
        if not isinstance(path_item, Mapping):
            continue
        out.append(f"  {json.dumps(path_key, ensure_ascii=False)}: {{")
        for method in _HTTP_METHODS:
            op = path_item.get(method)
            if isinstance(op, Mapping):
                op_ts = _render_operation(op, indent=4)
                out.append(f"    {method}: {op_ts};")
        out.append("  };")
    out.append("}")
    out.append("")
    return "\n".join(out)


def check_or_write_many(
    *,
    out_paths: Sequence[Path],
    check: bool,
    schema: Mapping[str, Any] | None = None,
) -> int:
    resolved_schema = export_openapi_schema() if schema is None else schema
    rendered = render_openapi_typescript(resolved_schema)
    rc = 0
    for out_path in out_paths:
        if check:
            if not out_path.exists():
                print(
                    f"[openapi-types] FAIL: missing generated file: {out_path}\n"
                    "Regenerate with: uv run --project apps/api python -m tools.ci.generate_openapi_types",
                    file=sys.stderr,
                )
                rc = 1
                continue
            current = out_path.read_text(encoding="utf-8")
            if current == rendered:
                print(f"[openapi-types] PASS: {out_path} is up to date.")
                continue
            diff = list(
                difflib.unified_diff(
                    current.splitlines(),
                    rendered.splitlines(),
                    fromfile=str(out_path),
                    tofile="expected (from current FastAPI OpenAPI)",
                    lineterm="",
                )
            )
            preview = "\n".join(diff[:120])
            suffix = (
                f"\n... ({len(diff) - 120} more diff lines)" if len(diff) > 120 else ""
            )
            print(
                "[openapi-types] FAIL: OpenAPI TypeScript declarations are out of date.\n"
                f"{preview}{suffix}\n"
                "Regenerate with: uv run --project apps/api python -m tools.ci.generate_openapi_types",
                file=sys.stderr,
            )
            rc = 1
            continue

        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered, encoding="utf-8")
        print(f"[openapi-types] WROTE {out_path} ({len(rendered.splitlines())} lines)")
    return rc


def check_or_write(
    *,
    out_path: Path,
    check: bool,
    schema: Mapping[str, Any] | None = None,
) -> int:
    return check_or_write_many(out_paths=(out_path,), check=check, schema=schema)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate or verify TypeScript types from the FastAPI OpenAPI schema offline."
    )
    parser.add_argument(
        "--out",
        action="append",
        type=Path,
        default=None,
        help=(
            "Output path for generated TypeScript declarations. "
            "Repeat to target multiple frontends; defaults to both apps/web and apps/studio."
        ),
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Fail with a unified diff if any committed file does not match the current schema.",
    )
    args = parser.parse_args(argv)
    targets: Sequence[Path] = args.out if args.out else DEFAULT_OUTS
    return check_or_write_many(out_paths=targets, check=args.check)


if __name__ == "__main__":
    raise SystemExit(main())
