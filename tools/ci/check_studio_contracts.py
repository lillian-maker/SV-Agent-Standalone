"""Validate W0-2 Studio OpenAPI 3.1 contract, mocks, event stream, ADRs, and docs.

Uses only locked repository dependencies (PyYAML, jsonschema, FastAPI OpenAPI
models, and `tools.ci.scan_seller_sanitization`) with fail-closed checks.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml  # type: ignore[import-untyped]
from fastapi.openapi.models import OpenAPI
from jsonschema import Draft202012Validator  # type: ignore[import-untyped]
from jsonschema.exceptions import SchemaError  # type: ignore[import-untyped]
from pydantic import ValidationError

from tools.ci.generate_openapi_types import export_openapi_schema
from tools.ci.scan_seller_sanitization import (
    SanitizationRule,
    build_extra_neutrality_rules,
    load_soul_rules,
    scan_text,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
STUDIO_DIR_REL = Path("docs/product/studio")
CONTRACT_REL = STUDIO_DIR_REL / "api-contract.openapi.yaml"
MOCKS_MANIFEST_REL = STUDIO_DIR_REL / "mocks" / "manifest.json"
HTTP_METHODS = ("get", "put", "post", "delete", "patch", "options", "head")

REQUIRED_GROUPS: tuple[str, ...] = (
    "auth_session",
    "intent_start",
    "products_facts",
    "video_projects",
    "shots",
    "gates_assembly_delivery",
    "event_stream",
    "media_assets",
    "direct_uploads",
    "credits",
    "studio_metadata",
)

ALLOWED_STATUSES = frozenset({"existing_reusable", "existing_needs_adjustment", "new"})
FORBIDDEN_PAGINATION_PARAMS = frozenset({"offset", "page_number", "page_size"})

REQUIRED_ADRS: tuple[str, ...] = (
    "0018-web-session-auth-and-csrf.md",
    "0019-dual-surface-routing-and-mcp-origin-isolation.md",
    "0020-unified-storyboard-shots-and-multiclip-assembly.md",
    "0021-studio-api-sse-events-cancel-and-direct-upload.md",
    "0022-mcp-durable-runs-and-d72-auth.md",
    "0023-sell-price-card-ledger-port-and-managed-credentials.md",
    "0024-artifact-envelope-projection-and-sagepack-delivery.md",
    "0025-studio-frontend-app-and-design-system.md",
)

REQUIRED_ADR_SECTIONS: tuple[str, ...] = (
    "## 背景",
    "## 决定",
    "## 比较过的方案",
    "## 后果",
    "## 回滚方式",
)

REQUIRED_LIFECYCLE_EVENTS: tuple[str, ...] = (
    "project.created",
    "shot.generation_started",
    "shot.failed",
    "shot.regenerating",
    "shot.succeeded",
    "assembly.succeeded",
    "review.completed",
    "project.completed",
)

ALLOWED_URL_HOSTS = frozenset(
    {
        "127.0.0.1",
        "example.com",
        "shop.example.com",
        "cdn.example.com",
        "upload.example.com",
        "api.example.org",
        "example.org",
        "sagegogo.com",
        "video.sagegogo.com",
        "account.sagegogo.com",
        "auth.sagegogo.com",
        "help.sagegogo.com",
        "json-schema.org",
    }
)

STUDIO_FORBIDDEN_RULES: tuple[tuple[str, str, int], ...] = (
    ("STUDIO-PROVIDER-TOKENHUB", r"\btokenhub\b", re.IGNORECASE),
    ("STUDIO-PROVIDER-TENCENT", r"\btencent(?:cloud)?\b", re.IGNORECASE),
    ("STUDIO-PROVIDER-QCLOUD", r"\bqcloud\b", re.IGNORECASE),
    ("STUDIO-MODEL-PIXVERSE", r"\bpixverse\b", re.IGNORECASE),
    ("STUDIO-MODEL-KLING", r"\bkling\b", re.IGNORECASE),
    ("STUDIO-MODEL-SEEDANCE", r"\bseedance\b", re.IGNORECASE),
    ("STUDIO-MODEL-SEEDREAM", r"\bseedream\b", re.IGNORECASE),
    ("STUDIO-MODEL-VIDU", r"\bvidu\b", re.IGNORECASE),
    ("STUDIO-MODEL-HUNYUAN", r"\bhunyuan\b", re.IGNORECASE),
    ("STUDIO-MODEL-ELEVENLABS", r"\belevenlabs\b", re.IGNORECASE),
    ("STUDIO-COST-FIELD-CNY", r"\bestimated_cost_cny\b", re.IGNORECASE),
    ("STUDIO-COST-PER-CREDIT", r"\bcost_per_credit_cny\b", re.IGNORECASE),
    ("STUDIO-COST-UNIT-PRICE", r"\bunit_price\b", re.IGNORECASE),
)

_URL_RE = re.compile(r"https?://[^\s\"'<>)\]},]+")
_RFC3339_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$")
_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@dataclass(frozen=True, slots=True)
class ContractFinding:
    check: str
    location: str
    message: str

    def format(self) -> str:
        return f"[{self.check}] {self.location}: {self.message}"


def _resolve_soul_root(explicit: Path | str | None) -> Path:
    if explicit is not None and str(explicit).strip():
        return Path(explicit).resolve()
    raw = os.environ.get("SOUL_CONTRACTS_ROOT", "").strip()
    if not raw:
        raise FileNotFoundError(
            "SOUL_CONTRACTS_ROOT is not set and --soul-root was not provided."
        )
    return Path(raw).resolve()


def _build_sanitization_rules(soul_root: Path) -> tuple[SanitizationRule, ...]:
    soul_rules = load_soul_rules(soul_root)
    extra_rules = build_extra_neutrality_rules()
    studio_rules = tuple(
        SanitizationRule(
            rule_id=rule_id,
            category="studio_seller_surface",
            severity="hard_block",
            pattern=re.compile(pattern, flags),
            source="studio_contract",
            replacement_guidance="Use seller-facing product language without provider, model, or cost terms.",
        )
        for rule_id, pattern, flags in STUDIO_FORBIDDEN_RULES
    )
    return (*soul_rules, *extra_rules, *studio_rules)


def _scan_seller_text(
    text: str,
    *,
    location: str,
    rules: Sequence[SanitizationRule],
    check_urls: bool = True,
) -> list[ContractFinding]:
    findings: list[ContractFinding] = []
    for item in scan_text(text, rules, surface=location):
        findings.append(
            ContractFinding(
                check="sanitization",
                location=location,
                message=f"forbidden rule {item.rule_id} matched {item.match!r}",
            )
        )
    if check_urls:
        for match in _URL_RE.finditer(text):
            raw_url = match.group(0).rstrip(".")
            if raw_url.startswith(("https://example.com", "http://example.com")):
                continue
            host = (urlsplit(raw_url).hostname or "").lower()
            if host and host not in ALLOWED_URL_HOSTS:
                findings.append(
                    ContractFinding(
                        check="sanitization",
                        location=location,
                        message=f"forbidden external URL host {host!r} in synthetic contract/mock",
                    )
                )
    return findings


def _deref_schema(
    node: Any,
    root_components: Mapping[str, Any],
    *,
    _seen: frozenset[str] = frozenset(),
) -> Any:
    """Resolve local `#/components/schemas/*` refs for standalone Draft 2020-12 validation."""
    if isinstance(node, list):
        return [_deref_schema(item, root_components, _seen=_seen) for item in node]
    if not isinstance(node, Mapping):
        return node
    if "$ref" in node and isinstance(node["$ref"], str):
        ref = node["$ref"]
        prefix = "#/components/schemas/"
        if ref.startswith(prefix):
            name = ref[len(prefix) :]
            if name in _seen:
                return {"type": "object"}
            target = root_components.get(name)
            if isinstance(target, Mapping):
                resolved = _deref_schema(target, root_components, _seen=_seen | {name})
                if len(node) == 1:
                    return resolved
                merged = dict(resolved) if isinstance(resolved, dict) else {}
                for k, v in node.items():
                    if k != "$ref":
                        merged[k] = _deref_schema(v, root_components, _seen=_seen)
                return merged
        return dict(node)
    return {k: _deref_schema(v, root_components, _seen=_seen) for k, v in node.items()}


def _validate_value_formats(
    value: Any,
    schema: Mapping[str, Any],
    *,
    location: str,
) -> list[ContractFinding]:
    """Validate string formats (date-time UTC, uuid, email) alongside Draft 2020-12."""
    findings: list[ContractFinding] = []
    if isinstance(value, str):
        fmt = schema.get("format")
        if fmt == "date-time" and not _RFC3339_UTC_RE.fullmatch(value):
            findings.append(
                ContractFinding(
                    "format",
                    location,
                    f"date-time must be UTC ISO-8601 ending with 'Z', got {value!r}",
                )
            )
        elif fmt == "uuid" and not _UUID_RE.fullmatch(value):
            findings.append(
                ContractFinding("format", location, f"invalid UUID {value!r}")
            )
        elif fmt == "email" and not _EMAIL_RE.fullmatch(value):
            findings.append(
                ContractFinding("format", location, f"invalid email {value!r}")
            )
    elif isinstance(value, dict):
        props = schema.get("properties")
        if isinstance(props, Mapping):
            for key, item_val in value.items():
                prop_schema = props.get(key)
                if isinstance(prop_schema, Mapping):
                    findings.extend(
                        _validate_value_formats(
                            item_val, prop_schema, location=f"{location}.{key}"
                        )
                    )
    elif isinstance(value, list):
        item_schema = schema.get("items")
        if isinstance(item_schema, Mapping):
            for idx, item_val in enumerate(value):
                findings.extend(
                    _validate_value_formats(
                        item_val, item_schema, location=f"{location}[{idx}]"
                    )
                )
    return findings


def _check_schema_node(
    name: str,
    schema: Mapping[str, Any],
) -> list[ContractFinding]:
    findings: list[ContractFinding] = []
    props = schema.get("properties")
    if isinstance(props, Mapping):
        for prop_name, prop_schema in props.items():
            if not isinstance(prop_schema, Mapping):
                findings.append(
                    ContractFinding(
                        "schema-doc",
                        f"components.schemas.{name}.{prop_name}",
                        "property schema must be an object",
                    )
                )
                continue
            if not str(prop_schema.get("description") or "").strip():
                findings.append(
                    ContractFinding(
                        "schema-doc",
                        f"components.schemas.{name}.{prop_name}",
                        "missing property description",
                    )
                )
            has_type_marker = any(
                k in prop_schema
                for k in ("type", "$ref", "oneOf", "anyOf", "allOf", "enum", "const")
            )
            if not has_type_marker:
                findings.append(
                    ContractFinding(
                        "schema-doc",
                        f"components.schemas.{name}.{prop_name}",
                        "missing explicit type/$ref/enum definition",
                    )
                )
    return findings


def validate_adrs(repo_root: Path) -> list[ContractFinding]:
    findings: list[ContractFinding] = []
    adr_dir = repo_root / "docs" / "adr"
    for filename in REQUIRED_ADRS:
        path = adr_dir / filename
        if not path.is_file():
            findings.append(
                ContractFinding("adr", f"docs/adr/{filename}", "missing required ADR")
            )
            continue
        text = path.read_text(encoding="utf-8")
        if not any(status in text for status in ("Proposed", "Accepted")):
            findings.append(
                ContractFinding(
                    "adr",
                    f"docs/adr/{filename}",
                    "ADR status must be Proposed or Accepted",
                )
            )
        for heading in REQUIRED_ADR_SECTIONS:
            if heading not in text:
                findings.append(
                    ContractFinding(
                        "adr",
                        f"docs/adr/{filename}",
                        f"missing required section {heading!r}",
                    )
                )
    return findings


def validate_companion_docs(repo_root: Path) -> list[ContractFinding]:
    findings: list[ContractFinding] = []
    studio_dir = repo_root / STUDIO_DIR_REL
    checks: tuple[tuple[str, tuple[str, ...]], ...] = (
        (
            "product-spec.md",
            ("AD-9", "AD-10", "AD-11", "AD-12", "0026", "0027", "0028", "0029"),
        ),
        ("event-stream-contract.md", ("PostgreSQL", "Last-Event-ID")),
        (
            "delivery-envelope-comparison.md",
            (
                "sage-artifact-bundle-v1.schema.json",
                "sage-prd-native-operating-system-master-stable.md:129",
                "sage-prd-modules-and-nodes-spec-stable.md:67",
                "sage-decisions-native-agenticos-stable.md:3051",
                "sage-commercial-catalog-purchase-2026-12.v1.json",
                "1 点 = ¥0.1",
                "1 点 = ¥1",
            ),
        ),
        (
            "mcp-tools-comparison.md",
            (
                "sage-mcp-tools-v1.json",
                "D-72",
                "sage-decisions-native-agenticos-stable.md:2149",
                "sage_search",
                "sage_describe",
                "sage_upload",
                "sage_quote",
                "sage_run",
                "sage_provide_input",
                "sage_get_run",
                "sage_accept",
                "sage_appeal",
                "sage_balance",
                "sage_ad_diagnosis",
            ),
        ),
    )
    for filename, tokens in checks:
        path = studio_dir / filename
        if not path.is_file():
            findings.append(
                ContractFinding(
                    "docs", f"{STUDIO_DIR_REL}/{filename}", "missing companion document"
                )
            )
            continue
        text = path.read_text(encoding="utf-8")
        for token in tokens:
            if token not in text:
                findings.append(
                    ContractFinding(
                        "docs",
                        f"{STUDIO_DIR_REL}/{filename}",
                        f"missing required reference/token {token!r}",
                    )
                )
    return findings


def validate_openapi_contract(
    repo_root: Path,
    *,
    soul_root: Path | None = None,
) -> tuple[dict[str, Any] | None, list[ContractFinding]]:
    findings: list[ContractFinding] = []
    contract_path = repo_root / CONTRACT_REL
    if not contract_path.is_file():
        return None, [
            ContractFinding("openapi", str(CONTRACT_REL), "contract file not found")
        ]

    raw_text = contract_path.read_text(encoding="utf-8")
    try:
        spec = yaml.safe_load(raw_text)
    except yaml.YAMLError as exc:
        return None, [
            ContractFinding("openapi", str(CONTRACT_REL), f"invalid YAML: {exc}")
        ]

    if not isinstance(spec, dict):
        return None, [
            ContractFinding(
                "openapi", str(CONTRACT_REL), "OpenAPI document must be a mapping"
            )
        ]

    if not str(spec.get("openapi", "")).startswith("3.1"):
        findings.append(
            ContractFinding(
                "openapi", str(CONTRACT_REL), "openapi version must be 3.1.x"
            )
        )

    try:
        OpenAPI.model_validate(spec)
    except ValidationError as exc:
        findings.append(
            ContractFinding(
                "openapi",
                str(CONTRACT_REL),
                f"OpenAPI 3.1 model validation failed: {exc.errors()[:3]}",
            )
        )

    info_desc = str((spec.get("info") or {}).get("description") or "")
    if "1 点 = ¥0.1" not in info_desc and "1 credit = ¥0.1" not in info_desc:
        findings.append(
            ContractFinding(
                "credits-unit",
                "info.description",
                "must state credit unit convention '1 点 = ¥0.1' / '1 credit = ¥0.1'",
            )
        )

    components = ((spec.get("components") or {}).get("schemas")) or {}
    if not isinstance(components, dict):
        components = {}
    for schema_name, schema_obj in components.items():
        if not isinstance(schema_obj, Mapping):
            continue
        inlined = _deref_schema(schema_obj, components)
        try:
            Draft202012Validator.check_schema(inlined)
        except SchemaError as exc:
            findings.append(
                ContractFinding(
                    "json-schema",
                    f"components.schemas.{schema_name}",
                    f"invalid Draft 2020-12 schema: {exc}",
                )
            )
        findings.extend(_check_schema_node(schema_name, schema_obj))

    paths = spec.get("paths") or {}
    if not isinstance(paths, dict) or not paths:
        findings.append(
            ContractFinding("openapi", "paths", "paths must be a non-empty mapping")
        )
        return spec, findings

    seen_groups: set[str] = set()
    for path_key, path_item in paths.items():
        if not isinstance(path_item, Mapping):
            continue
        for method in HTTP_METHODS:
            op = path_item.get(method)
            if not isinstance(op, Mapping):
                continue
            loc = f"{method.upper()} {path_key}"
            tags = op.get("tags") or []
            if isinstance(tags, list):
                for tag in tags:
                    if isinstance(tag, str):
                        seen_groups.add(tag)
            status = op.get("x-sv-status")
            if status not in ALLOWED_STATUSES:
                findings.append(
                    ContractFinding(
                        "metadata",
                        loc,
                        f"x-sv-status must be one of {sorted(ALLOWED_STATUSES)}, got {status!r}",
                    )
                )
            for ext_key in ("x-sv-owner-session", "x-sv-auth", "x-sv-idempotency"):
                if not str(op.get(ext_key) or "").strip():
                    findings.append(
                        ContractFinding(
                            "metadata", loc, f"missing required extension {ext_key}"
                        )
                    )
            params = op.get("parameters") or []
            has_cursor = False
            if isinstance(params, list):
                for param in params:
                    if not isinstance(param, Mapping):
                        continue
                    pname = str(param.get("name") or "")
                    if (
                        param.get("in") == "query"
                        and pname in FORBIDDEN_PAGINATION_PARAMS
                    ):
                        findings.append(
                            ContractFinding(
                                "cursor-pagination",
                                loc,
                                f"forbidden offset pagination query param {pname!r}",
                            )
                        )
                    if param.get("in") == "query" and pname == "cursor":
                        has_cursor = True
            if has_cursor:
                resp_200 = (op.get("responses") or {}).get("200") or {}
                content = (resp_200.get("content") or {}).get("application/json") or {}
                schema = content.get("schema")
                resolved = (
                    _deref_schema(schema, components)
                    if isinstance(schema, Mapping)
                    else {}
                )
                props = (
                    resolved.get("properties") if isinstance(resolved, Mapping) else {}
                )
                required_cursor_keys = {"items", "next_cursor", "has_more"}
                if not isinstance(props, Mapping) or not required_cursor_keys.issubset(
                    props.keys()
                ):
                    findings.append(
                        ContractFinding(
                            "cursor-pagination",
                            loc,
                            "cursor-paginated response must define items, next_cursor, has_more",
                        )
                    )

    missing_groups = [g for g in REQUIRED_GROUPS if g not in seen_groups]
    if missing_groups:
        findings.append(
            ContractFinding(
                "coverage",
                str(CONTRACT_REL),
                f"missing required resource group tags: {missing_groups}",
            )
        )

    if soul_root is not None:
        rules = _build_sanitization_rules(soul_root)
        findings.extend(
            _scan_seller_text(
                raw_text, location=str(CONTRACT_REL), rules=rules, check_urls=True
            )
        )

    return spec, findings


def validate_app_parity(
    repo_root: Path,
    *,
    implemented_sessions: frozenset[str] = frozenset(),
) -> list[ContractFinding]:
    """Compare existing_reusable (and any implemented session) routes against FastAPI."""
    contract_path = repo_root / CONTRACT_REL
    if not contract_path.is_file():
        return [
            ContractFinding("app-parity", str(CONTRACT_REL), "contract file not found")
        ]
    spec = yaml.safe_load(contract_path.read_text(encoding="utf-8"))
    if not isinstance(spec, dict):
        return [
            ContractFinding("app-parity", str(CONTRACT_REL), "invalid YAML mapping")
        ]

    param_components = ((spec.get("components") or {}).get("parameters")) or {}
    if not isinstance(param_components, Mapping):
        param_components = {}

    def _path_param_names(raw_params: Any) -> set[str]:
        names: set[str] = set()
        if not isinstance(raw_params, list):
            return names
        for p in raw_params:
            if not isinstance(p, Mapping):
                continue
            resolved = p
            ref = p.get("$ref")
            if isinstance(ref, str) and ref.startswith("#/components/parameters/"):
                target = param_components.get(ref[len("#/components/parameters/") :])
                if isinstance(target, Mapping):
                    resolved = target
            if resolved.get("in") == "path" and isinstance(resolved.get("name"), str):
                names.add(resolved["name"])
        return names

    live_schema = export_openapi_schema()
    live_paths = live_schema.get("paths") or {}
    findings: list[ContractFinding] = []
    for path_key, path_item in (spec.get("paths") or {}).items():
        if not isinstance(path_item, Mapping):
            continue
        for method in HTTP_METHODS:
            op = path_item.get(method)
            if not isinstance(op, Mapping):
                continue
            status = op.get("x-sv-status")
            owner = str(op.get("x-sv-owner-session") or "")
            should_check = status == "existing_reusable" or (
                owner in implemented_sessions
            )
            if not should_check:
                continue
            loc = f"{method.upper()} {path_key}"
            live_item = live_paths.get(path_key)
            if not isinstance(live_item, Mapping) or method not in live_item:
                findings.append(
                    ContractFinding(
                        "app-parity",
                        loc,
                        f"operation marked {status!r} missing from live FastAPI OpenAPI",
                    )
                )
                continue
            live_op = live_item[method]
            draft_path_params = _path_param_names(op.get("parameters"))
            live_path_params = _path_param_names(live_op.get("parameters"))
            if draft_path_params != live_path_params:
                findings.append(
                    ContractFinding(
                        "app-parity",
                        loc,
                        f"path parameter mismatch: draft={sorted(draft_path_params)} live={sorted(live_path_params)}",
                    )
                )
            draft_2xx = {
                str(code)
                for code in (op.get("responses") or {})
                if str(code).startswith("2")
            }
            live_2xx = {
                str(code)
                for code in (live_op.get("responses") or {})
                if str(code).startswith("2")
            }
            if not draft_2xx.issubset(live_2xx):
                findings.append(
                    ContractFinding(
                        "app-parity",
                        loc,
                        f"2xx response status mismatch: draft={sorted(draft_2xx)} live={sorted(live_2xx)}",
                    )
                )
    return findings


def validate_mocks(
    repo_root: Path,
    spec: Mapping[str, Any],
    *,
    soul_root: Path | None = None,
) -> list[ContractFinding]:
    findings: list[ContractFinding] = []
    manifest_path = repo_root / MOCKS_MANIFEST_REL
    if not manifest_path.is_file():
        return [
            ContractFinding("mocks", str(MOCKS_MANIFEST_REL), "mocks manifest missing")
        ]
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    mocks_root = manifest_path.parent
    components = ((spec.get("components") or {}).get("schemas")) or {}
    paths = spec.get("paths") or {}

    rules = _build_sanitization_rules(soul_root) if soul_root is not None else ()
    expected_ops: set[tuple[str, str]] = set()
    for path_key, path_item in paths.items():
        if not isinstance(path_item, Mapping):
            continue
        for method in HTTP_METHODS:
            if isinstance(path_item.get(method), Mapping):
                expected_ops.add((method.upper(), path_key))

    seen_success: set[tuple[str, str]] = set()
    seen_error: set[tuple[str, str]] = set()

    for rel_file in manifest.get("endpoint_files", []):
        file_path = mocks_root / rel_file
        if not file_path.is_file():
            findings.append(
                ContractFinding("mocks", str(rel_file), "referenced mock file missing")
            )
            continue
        raw_text = file_path.read_text(encoding="utf-8")
        if rules:
            findings.extend(
                _scan_seller_text(
                    raw_text,
                    location=f"mocks/{rel_file}",
                    rules=rules,
                    check_urls=True,
                )
            )
        payload = json.loads(raw_text)
        samples = payload.get("samples", [])
        if not isinstance(samples, list):
            findings.append(
                ContractFinding("mocks", f"mocks/{rel_file}", "samples must be a list")
            )
            continue
        for sample in samples:
            sample_id = str(sample.get("id") or "<unnamed>")
            method = str(sample.get("method") or "").upper()
            path_key = str(sample.get("path") or "")
            status_code = sample.get("status")
            content_type = str(sample.get("content_type") or "")
            loc = f"mocks/{rel_file}#{sample_id} ({method} {path_key} {status_code})"

            if (method, path_key) not in expected_ops:
                findings.append(
                    ContractFinding(
                        "mocks", loc, "mock references unknown OpenAPI operation"
                    )
                )
                continue
            op = paths[path_key][method.lower()]
            if not isinstance(status_code, int):
                findings.append(
                    ContractFinding("mocks", loc, "status must be an integer")
                )
                continue

            if "request" in sample and sample["request"] is not None:
                req_body = op.get("requestBody") or {}
                req_ct = str(sample.get("request_content_type") or "application/json")
                req_media = (req_body.get("content") or {}).get(req_ct)
                if not isinstance(req_media, Mapping) or "schema" not in req_media:
                    findings.append(
                        ContractFinding(
                            "mocks", loc, f"no requestBody schema for {req_ct!r}"
                        )
                    )
                else:
                    inlined_req = _deref_schema(req_media["schema"], components)
                    validator = Draft202012Validator(inlined_req)
                    for err in validator.iter_errors(sample["request"]):
                        findings.append(
                            ContractFinding(
                                "mock-schema", loc, f"request mismatch: {err.message}"
                            )
                        )
                    findings.extend(
                        _validate_value_formats(
                            sample["request"], inlined_req, location=f"{loc}.request"
                        )
                    )

            responses = op.get("responses") or {}
            resp_obj = responses.get(str(status_code))
            if not isinstance(resp_obj, Mapping):
                findings.append(
                    ContractFinding(
                        "mocks",
                        loc,
                        f"status {status_code} is not declared in OpenAPI responses",
                    )
                )
                continue
            resp_content = resp_obj.get("content") or {}
            if resp_content:
                media = resp_content.get(content_type)
                if not isinstance(media, Mapping):
                    findings.append(
                        ContractFinding(
                            "mocks",
                            loc,
                            f"content_type {content_type!r} not declared for status {status_code}",
                        )
                    )
                elif (
                    content_type in {"application/json", "application/problem+json"}
                    and "schema" in media
                ):
                    inlined_resp = _deref_schema(media["schema"], components)
                    validator = Draft202012Validator(inlined_resp)
                    for err in validator.iter_errors(sample.get("response")):
                        findings.append(
                            ContractFinding(
                                "mock-schema", loc, f"response mismatch: {err.message}"
                            )
                        )
                    findings.extend(
                        _validate_value_formats(
                            sample.get("response"),
                            inlined_resp,
                            location=f"{loc}.response",
                        )
                    )

            if 200 <= status_code < 400:
                seen_success.add((method, path_key))
            elif status_code >= 400:
                if content_type != "application/problem+json":
                    findings.append(
                        ContractFinding(
                            "mocks",
                            loc,
                            "error mock must use application/problem+json (RFC 9457)",
                        )
                    )
                seen_error.add((method, path_key))

    for op_key in sorted(expected_ops):
        if op_key not in seen_success:
            findings.append(
                ContractFinding(
                    "mock-coverage",
                    f"{op_key[0]} {op_key[1]}",
                    "missing success mock sample",
                )
            )
        if op_key not in seen_error:
            findings.append(
                ContractFinding(
                    "mock-coverage",
                    f"{op_key[0]} {op_key[1]}",
                    "missing error mock sample",
                )
            )

    return findings


def validate_event_sequence(
    repo_root: Path,
    *,
    soul_root: Path | None = None,
) -> list[ContractFinding]:
    findings: list[ContractFinding] = []
    manifest_path = repo_root / MOCKS_MANIFEST_REL
    if not manifest_path.is_file():
        return [
            ContractFinding("events", str(MOCKS_MANIFEST_REL), "mocks manifest missing")
        ]
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    rel_file = manifest.get("event_sequence_file")
    if not rel_file:
        return [
            ContractFinding(
                "events", str(MOCKS_MANIFEST_REL), "missing event_sequence_file"
            )
        ]
    event_path = manifest_path.parent / rel_file
    if not event_path.is_file():
        return [ContractFinding("events", str(rel_file), "event sequence file missing")]

    raw_text = event_path.read_text(encoding="utf-8")
    if soul_root is not None:
        rules = _build_sanitization_rules(soul_root)
        findings.extend(
            _scan_seller_text(
                raw_text, location=f"mocks/{rel_file}", rules=rules, check_urls=True
            )
        )

    payload = json.loads(raw_text)
    events = payload.get("events")
    if not isinstance(events, list) or not events:
        return [
            ContractFinding("events", f"mocks/{rel_file}", "events must be non-empty")
        ]

    expected_seq = 1
    seen_types: list[str] = []
    project_id = payload.get("project_id")
    for idx, ev in enumerate(events):
        loc = f"mocks/{rel_file}[{idx}]"
        if not isinstance(ev, Mapping):
            findings.append(ContractFinding("events", loc, "event must be an object"))
            continue
        seq = ev.get("sequence")
        if seq != expected_seq:
            findings.append(
                ContractFinding(
                    "events",
                    loc,
                    f"sequence must be strictly monotonic from 1 (expected {expected_seq}, got {seq!r})",
                )
            )
        expected_seq += 1
        ev_type = str(ev.get("event_type") or "")
        if not ev_type:
            findings.append(ContractFinding("events", loc, "missing event_type"))
        seen_types.append(ev_type)
        occurred = ev.get("occurred_at")
        if not isinstance(occurred, str) or not _RFC3339_UTC_RE.fullmatch(occurred):
            findings.append(
                ContractFinding(
                    "events", loc, f"occurred_at must be UTC ISO-8601, got {occurred!r}"
                )
            )
        if project_id and ev.get("project_id") != project_id:
            findings.append(ContractFinding("events", loc, "event project_id mismatch"))
        if not isinstance(ev.get("payload"), Mapping):
            findings.append(
                ContractFinding("events", loc, "event payload must be an object")
            )

    last_pos = -1
    for required_type in REQUIRED_LIFECYCLE_EVENTS:
        try:
            pos = seen_types.index(required_type, last_pos + 1)
        except ValueError:
            findings.append(
                ContractFinding(
                    "events",
                    f"mocks/{rel_file}",
                    f"missing required lifecycle event {required_type!r} in order",
                )
            )
            continue
        last_pos = pos
        if required_type == "review.completed":
            verdict = (events[pos].get("payload") or {}).get("verdict")
            if verdict != "pass":
                findings.append(
                    ContractFinding(
                        "events",
                        f"mocks/{rel_file}[{pos}]",
                        f"review.completed verdict must be 'pass', got {verdict!r}",
                    )
                )

    return findings


def run_all_checks(
    repo_root: Path,
    *,
    soul_root: Path,
    check_app_parity: bool = True,
    implemented_sessions: frozenset[str] = frozenset(),
) -> list[ContractFinding]:
    findings: list[ContractFinding] = []
    findings.extend(validate_adrs(repo_root))
    findings.extend(validate_companion_docs(repo_root))
    spec, spec_findings = validate_openapi_contract(repo_root, soul_root=soul_root)
    findings.extend(spec_findings)
    if spec is not None:
        findings.extend(validate_mocks(repo_root, spec, soul_root=soul_root))
    findings.extend(validate_event_sequence(repo_root, soul_root=soul_root))
    if check_app_parity:
        findings.extend(
            validate_app_parity(repo_root, implemented_sessions=implemented_sessions)
        )
    return findings


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate Studio OpenAPI 3.1 contract, mocks, event stream, and ADRs."
    )
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    parser.add_argument("--soul-root", type=Path, default=None)
    parser.add_argument("--check-app-parity", action="store_true")
    parser.add_argument(
        "--implemented-sessions",
        default="",
        help="Comma-separated sessions (e.g. B1,B2) to enforce against live FastAPI OpenAPI.",
    )
    args = parser.parse_args(argv)

    try:
        soul_root = _resolve_soul_root(args.soul_root)
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    sessions = frozenset(
        item.strip() for item in args.implemented_sessions.split(",") if item.strip()
    )
    findings = run_all_checks(
        args.repo_root.resolve(),
        soul_root=soul_root,
        check_app_parity=args.check_app_parity,
        implemented_sessions=sessions,
    )
    if findings:
        for finding in findings:
            print(finding.format(), file=sys.stderr)
        print(f"STUDIO_CONTRACTS_FAILED count={len(findings)}", file=sys.stderr)
        return 1

    print(
        "PASS: studio OpenAPI 3.1 contract, mocks, event sequence, ADRs, and docs validated"
        + (" (+app-parity)" if args.check_app_parity else "")
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
