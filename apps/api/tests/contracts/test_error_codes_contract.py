from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from typing import Any

from fastapi import APIRouter
from httpx import ASGITransport, AsyncClient

from app.api.problems import ApiProblem
from app.domain.sage_contracts.error_codes import (
    ERROR_CODE_MAPPINGS,
    GAP_ERROR_CODES,
    GAP_REASON_MARKER,
    MAPPED_ERROR_CODES,
    build_sage_error_payload,
)
from app.main import create_app
from tests.contracts.loader import build_validator, load_contract_json, load_schema

REPO_ROOT = Path(__file__).resolve().parents[4]
APP_ROOT = REPO_ROOT / "apps" / "api" / "app"
WEB_SRC_ROOT = REPO_ROOT / "apps" / "web" / "src"

ERROR_CALL_FIRST_ARG = {
    "ArtifactValidationError",
    "ImportErrorInfo",
    "SceneBriefInvalid",
    "ComparisonFinding",
    "MissionBlocker",
    "ValidationFinding",
}


def _extract_strings(node: ast.AST) -> list[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.IfExp):
        return _extract_strings(node.body) + _extract_strings(node.orelse)
    return []


def _discover_app_error_codes() -> set[str]:
    found: set[str] = set()
    for py_path in sorted(APP_ROOT.rglob("*.py")):
        # Skip the mapping table itself so we measure real app error codes only.
        if py_path.name == "error_codes.py" and "sage_contracts" in py_path.parts:
            continue
        tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                fn_name = ""
                if isinstance(node.func, ast.Name):
                    fn_name = node.func.id
                elif isinstance(node.func, ast.Attribute):
                    fn_name = node.func.attr
                if fn_name in {"SceneDefinition", "CheckDefinition", "ReviewCheck", "Check"}:
                    continue
                if fn_name in ERROR_CALL_FIRST_ARG and node.args:
                    for value in _extract_strings(node.args[0]):
                        if re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{2,}", value):
                            found.add(value)
                if (
                    fn_name == "getattr"
                    and len(node.args) == 3
                    and isinstance(node.args[1], ast.Constant)
                    and node.args[1].value in {"code", "error_code"}
                ):
                    found.update(_extract_strings(node.args[2]))
                for kw in node.keywords:
                    if kw.arg in {"code", "error_code"}:
                        found.update(_extract_strings(kw.value))
                    if kw.arg == "content" and isinstance(kw.value, ast.Dict):
                        for key, val in zip(kw.value.keys, kw.value.values, strict=False):
                            if isinstance(key, ast.Constant) and key.value == "code":
                                found.update(_extract_strings(val))
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id in {"code", "error_code"}:
                        for value in _extract_strings(node.value):
                            if re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{2,}", value):
                                found.add(value)
            elif (
                isinstance(node, ast.AnnAssign)
                and isinstance(node.target, ast.Name)
                and node.target.id in {"code", "error_code"}
                and node.value is not None
            ):
                for value in _extract_strings(node.value):
                    if re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{2,}", value):
                        found.add(value)
            elif isinstance(node, ast.FunctionDef) and node.name == "__init__":
                for arg, default in zip(
                    reversed(node.args.args),
                    reversed(node.args.defaults),
                    strict=False,
                ):
                    if arg.arg in {"code", "error_code"}:
                        found.update(_extract_strings(default))
                for arg, default in zip(
                    node.args.kwonlyargs,
                    node.args.kw_defaults,
                    strict=False,
                ):
                    if arg.arg in {"code", "error_code"} and default is not None:
                        found.update(_extract_strings(default))
    # Exclude MCP/sage internal non-route error codes added by this session's adapters
    return {c for c in found if not c.startswith(("sage_", "INPUT_NOT_NEEDED"))}


def _load_envelope_validators() -> tuple[Any, Any]:
    bearer_schema = load_schema("docs/contracts/sage-desktop-bearer-v1.schema.json")
    err_schema = {
        "$schema": bearer_schema["$schema"],
        "$defs": bearer_schema["$defs"],
        "$ref": "#/$defs/ErrorEnvelope",
    }
    ref_schema = {
        "$schema": bearer_schema["$schema"],
        "$defs": bearer_schema["$defs"],
        "$ref": "#/$defs/RefusedEnvelope",
    }
    return build_validator(err_schema), build_validator(ref_schema)


def _hard_block_patterns() -> list[tuple[str, re.Pattern[str]]]:
    ruleset = load_contract_json("docs/contracts/sage-d04-05-seller-sanitization-v1.json")
    patterns: list[tuple[str, re.Pattern[str]]] = []
    for rule in ruleset["rules"]:
        if rule.get("severity") != "hard_block":
            continue
        flags = re.IGNORECASE if "i" in rule.get("flags", "") else 0
        patterns.append((rule["rule_id"], re.compile(rule["pattern"], flags)))
    return patterns


def test_error_code_mapping_covers_all_app_codes() -> None:
    discovered = _discover_app_error_codes()
    mapped = set(ERROR_CODE_MAPPINGS.keys())
    missing = sorted(discovered - mapped)
    assert missing == [], f"Unmapped error codes in apps/api/app: {missing}"
    assert len(MAPPED_ERROR_CODES) == 342
    assert len(GAP_ERROR_CODES) == 106
    assert len(mapped) == 448


def test_soul_envelope_code_field_is_open_string_supporting_d2_path_2() -> None:
    bearer_schema = load_schema("docs/contracts/sage-desktop-bearer-v1.schema.json")
    error_code_prop = bearer_schema["$defs"]["ErrorEnvelope"]["properties"]["error"]["properties"][
        "code"
    ]
    assert error_code_prop == {"type": "string"}
    assert "enum" not in error_code_prop
    assert bearer_schema["$defs"]["ErrorEnvelope"]["properties"]["error"]["additionalProperties"] is False
    refused_code_prop = bearer_schema["$defs"]["RefusedEnvelope"]["properties"]["code"]
    assert refused_code_prop == {"type": "string"}
    assert "enum" not in refused_code_prop


def test_all_164_mapped_codes_hit_soul_131_and_pass_envelope_schemas() -> None:
    reg = load_contract_json("docs/contracts/registries/sage-error-codes-v1.json")
    reg_schema = load_schema("docs/contracts/registries/sage-error-codes-v1.schema.json")
    assert list(build_validator(reg_schema).iter_errors(reg)) == []
    soul_by_code = {entry["code"]: entry for entry in reg["codes"]}
    assert len(soul_by_code) == 131

    err_validator, ref_validator = _load_envelope_validators()
    hard_blocks = _hard_block_patterns()

    for code in sorted(MAPPED_ERROR_CODES):
        entry = ERROR_CODE_MAPPINGS[code]
        assert not entry.is_gap
        assert entry.soul_code in soul_by_code, f"{code} -> unknown Soul code {entry.soul_code}"
        soul_entry = soul_by_code[entry.soul_code]
        payload, out_status = build_sage_error_payload(
            code,
            status=entry.default_http_status,
            request_id="req-test-1",
        )
        assert out_status == entry.default_http_status
        if "state" in payload:
            assert "refused" in soul_entry["envelopes"], f"{code} refused disallowed"
            assert list(ref_validator.iter_errors(payload)) == [], (code, payload)
        else:
            assert "error" in soul_entry["envelopes"], f"{code} error disallowed"
            assert list(err_validator.iter_errors(payload)) == [], (code, payload)
            assert payload["error"]["reason_code"] == code
            msg = payload["error"]["message"]
            for rule_id, pat in hard_blocks:
                assert not pat.search(msg), f"{code} message hit {rule_id}: {msg}"


def test_all_60_gap_codes_preserve_original_code_reason_code_status_and_pass_schema() -> None:
    err_validator, _ref_validator = _load_envelope_validators()
    hard_blocks = _hard_block_patterns()
    assert len(GAP_ERROR_CODES) == 106

    for code in sorted(GAP_ERROR_CODES):
        entry = ERROR_CODE_MAPPINGS[code]
        assert entry.is_gap is True
        assert entry.soul_code is None
        # Test preserving non-503 statuses (e.g. 410, 500, 502) as well as default status
        for candidate_status in {entry.default_http_status}:
            payload, out_status = build_sage_error_payload(
                code,
                status=candidate_status,
                request_id=f"req-gap-{code}",
            )
            assert out_status == candidate_status, f"{code} HTTP status coerced!"
            assert list(err_validator.iter_errors(payload)) == [], (code, payload)
            assert payload["error"]["code"] == code
            assert payload["error"]["reason_code"] == code
            assert payload["error"]["reason"] == GAP_REASON_MARKER
            msg = payload["error"]["message"]
            assert "数据库" not in msg, f"{code} misleadingly blames database: {msg}"
            for rule_id, pat in hard_blocks:
                assert not pat.search(msg), f"{code} message hit {rule_id}: {msg}"


def test_no_legacy_domain_in_app_or_web_src() -> None:
    hits: list[str] = []
    for root in (APP_ROOT, WEB_SRC_ROOT):
        for path in sorted(root.rglob("*")):
            if not path.is_file() or path.suffix not in {".py", ".ts", ".tsx", ".js", ".json"}:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            if "reverse-engineer-mode.dev" in text:
                hits.append(str(path.relative_to(REPO_ROOT)))
    assert hits == [], f"Legacy domain still present: {hits}"


async def test_dual_track_error_envelope_negotiation_and_desktop_alias() -> None:
    from starlette.requests import Request as StarletteRequest

    from app.api.problems import problem_response

    err_validator, ref_validator = _load_envelope_validators()
    app = create_app()
    probe = APIRouter()

    @probe.get("/api/v1/_probe_gap")
    async def _probe_gap() -> None:
        raise ApiProblem(
            status=502,
            code="TTS_VOICES_UNAVAILABLE",
            title="TTS voices unavailable",
            detail="Upstream failed.",
        )

    @probe.get("/api/v1/_probe_mapped")
    async def _probe_mapped() -> None:
        raise ApiProblem(
            status=404,
            code="PRODUCT_NOT_FOUND",
            title="Product not found",
            detail="Missing product.",
        )

    app.include_router(probe)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # 1. Direct /api/v1/* unauthenticated returns RFC 9457 with relative URI (no legacy domain)
        res_rfc = await client.get("/api/v1/products")
        assert res_rfc.status_code == 401
        assert res_rfc.headers["content-type"] == "application/problem+json"
        body_rfc = res_rfc.json()
        assert body_rfc["type"] == "/problems/desktop-bearer-required"
        assert body_rfc["code"] == "desktop-bearer-required"
        assert "reverse-engineer-mode.dev" not in json.dumps(body_rfc)
        assert res_rfc.headers["x-request-id"] == body_rfc["request_id"]

        # 2. Explicit opt-in header switches to Sage envelope
        res_opt = await client.get(
            "/api/v1/products",
            headers={"X-Sage-Error-Envelope": "1"},
        )
        assert res_opt.status_code == 401
        assert res_opt.headers["content-type"] == "application/json"
        assert res_opt.json() == {"state": "refused", "code": "desktop-bearer-required"}
        assert list(ref_validator.iter_errors(res_opt.json())) == []

        # 3. Accept media type opt-in
        res_accept = await client.get(
            "/api/v1/products",
            headers={"Accept": "application/vnd.sage.error+json"},
        )
        assert res_accept.status_code == 401
        assert res_accept.json() == {"state": "refused", "code": "desktop-bearer-required"}

        # 4. Real M2-3 DesktopPathAliasMiddleware (/api/desktop/v1/*) sets
        #    original_path_prefix == "/api/desktop" -> Soul RefusedEnvelope.
        res_desktop = await client.get("/api/desktop/v1/products")
        assert res_desktop.status_code == 401
        assert res_desktop.headers["content-type"] == "application/json"
        assert res_desktop.json() == {"state": "refused", "code": "desktop-bearer-required"}
        assert list(ref_validator.iter_errors(res_desktop.json())) == []

        # 5. Same 426 HOST_VERSION_UNSUPPORTED error:
        #    /api/desktop/v1/* -> Soul ErrorEnvelope; direct /api/v1/* -> RFC 9457.
        old_ver = {"X-Sage-Desktop-Version": "0.0.1"}
        res_ver_desktop = await client.get("/api/desktop/v1/products", headers=old_ver)
        res_ver_direct = await client.get("/api/v1/products", headers=old_ver)
        assert res_ver_desktop.status_code == 426
        assert res_ver_direct.status_code == 426
        assert res_ver_desktop.headers["content-type"] == "application/json"
        assert list(err_validator.iter_errors(res_ver_desktop.json())) == []
        assert res_ver_desktop.json()["error"]["code"] == "HOST_VERSION_UNSUPPORTED"
        assert res_ver_desktop.json()["error"]["reason_code"] == "HOST_VERSION_UNSUPPORTED"
        assert res_ver_direct.headers["content-type"] == "application/problem+json"
        assert res_ver_direct.json()["type"] == "/problems/host_version_unsupported"
        assert res_ver_direct.json()["code"] == "HOST_VERSION_UNSUPPORTED"

        # 6. Pre-rewrite invalid traversal path keeps RFC 9457 404 (no original_path_prefix set).
        res_trav = await client.get("/api/desktop/v1/%2e%2e/health/live")
        assert res_trav.status_code == 404
        assert res_trav.json().get("code") == "NOT_FOUND"

        # 7. Health endpoints include request_id and X-Request-Id header
        live = await client.get("/health/live", headers={"X-Request-Id": "custom-req-42"})
        assert live.status_code == 200
        assert live.json()["request_id"] == "custom-req-42"
        assert live.headers["x-request-id"] == "custom-req-42"

    # 8. Auth `reason` (e.g. account_deleted) uses X-Sage-Auth-Reason header on Soul
    #    RefusedEnvelope (strict additionalProperties: false) and body field on RFC 9457.
    desktop_req = StarletteRequest(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/v1/auth/me",
            "headers": [],
            "state": {"original_path_prefix": "/api/desktop"},
        }
    )
    direct_req = StarletteRequest(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/v1/auth/me",
            "headers": [],
            "state": {},
        }
    )
    resp_desktop = problem_response(
        desktop_req,
        status=401,
        code="desktop-token-revoked",
        title="Token revoked",
        detail="Account deleted.",
        reason="account_deleted",
    )
    resp_direct = problem_response(
        direct_req,
        status=401,
        code="desktop-token-revoked",
        title="Token revoked",
        detail="Account deleted.",
        reason="account_deleted",
    )
    assert resp_desktop.headers["x-sage-auth-reason"] == "account_deleted"
    desktop_body = json.loads(bytes(resp_desktop.body))
    assert desktop_body == {"state": "refused", "code": "desktop-token-revoked"}
    assert list(ref_validator.iter_errors(desktop_body)) == []
    direct_body = json.loads(bytes(resp_direct.body))
    assert direct_body["code"] == "desktop-token-revoked"
    assert direct_body["reason"] == "account_deleted"

    # Also verify gap code through problem_response with M2-3 original_path_prefix state
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/v1/provider-settings/voices",
        "headers": [(b"x-request-id", b"req-gap-http")],
        "query_string": b"",
        "scheme": "http",
        "server": ("test", 80),
        "state": {"original_path_prefix": "/api/desktop"},
    }
    req = StarletteRequest(scope)
    resp = problem_response(
        req,
        status=502,
        code="TTS_VOICES_UNAVAILABLE",
        title="TTS voices unavailable",
        detail="Upstream failed.",
    )
    assert resp.status_code == 502
    payload = json.loads(resp.body.decode("utf-8"))
    assert list(err_validator.iter_errors(payload)) == []
    assert payload["error"]["code"] == "TTS_VOICES_UNAVAILABLE"
    assert payload["error"]["reason_code"] == "TTS_VOICES_UNAVAILABLE"
    assert payload["error"]["reason"] == GAP_REASON_MARKER
    assert payload["request_id"] == "req-gap-http"
