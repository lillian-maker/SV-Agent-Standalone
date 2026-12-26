from __future__ import annotations

import re
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from apps.api.tests.contracts.loader import build_validator, load_schema

INGRESS_SCHEMA_FILE = "docs/contracts/schemas/sage-ingress-routing-contract-v1.schema.json"
WEB_NGINX_CONF = _REPO_ROOT / "apps" / "web" / "nginx.conf"
REVERSE_PROXY_CONF = _REPO_ROOT / "infra" / "reverse-proxy.example.conf"
CONSOLE_LOC_CONF = _REPO_ROOT / "infra" / "nginx-console-location.conf"

EXPECTED_RESTORE_PATHS = ["/api/desktop/", "/mcp/v1", "/mcp/v1/"]


def _parse_location_blocks(text: str) -> list[tuple[str, str]]:
    """Extract (header, body) for every nginx `location ... { ... }` block."""
    blocks: list[tuple[str, str]] = []
    for match in re.finditer(r"location\s+([^{]+?)\s*\{", text):
        header = match.group(1).strip()
        depth = 1
        idx = match.end()
        start = idx
        while idx < len(text) and depth > 0:
            if text[idx] == "{":
                depth += 1
            elif text[idx] == "}":
                depth -= 1
            idx += 1
        blocks.append((header, text[start : idx - 1]))
    return blocks


def _strip_location_blocks(text: str) -> str:
    """Return config text outside location blocks (for server-level assertions)."""
    out: list[str] = []
    pos = 0
    for match in re.finditer(r"location\s+[^{]+?\s*\{", text):
        out.append(text[pos : match.start()])
        depth = 1
        idx = match.end()
        while idx < len(text) and depth > 0:
            if text[idx] == "{":
                depth += 1
            elif text[idx] == "}":
                depth -= 1
            idx += 1
        pos = idx
    out.append(text[pos:])
    return "".join(out)


def _strip_comments(text: str) -> str:
    return "\n".join(
        line for line in text.splitlines() if not line.lstrip().startswith("#")
    )


def test_ingress_contract_manifest_validates_with_exact_three_restore_paths() -> None:
    schema = load_schema(INGRESS_SCHEMA_FILE)
    restore_enum = (
        schema["properties"]["authorization_boundary"]["properties"]["restore_paths"][
            "items"
        ]["enum"]
    )
    assert restore_enum == EXPECTED_RESTORE_PATHS

    manifest = {
        "contract": "sage-ingress-routing-contract-v1",
        "contract_version": "1.4",
        "updated_at": "2026-12-26",
        "deployment_agnostic": True,
        "host_classes": [
            {"id": "well_known", "purpose": "RFC 9728 OAuth protected resource metadata"},
            {"id": "oauth", "purpose": "OAuth discovery/authorization routes"},
            {"id": "mcp", "purpose": "JSON-RPC 2.0 MCP endpoint"},
            {"id": "desktop_api", "purpose": "Desktop Bearer alias /api/desktop/v1/*"},
            {"id": "store_api", "purpose": "Store REST API"},
            {"id": "install", "purpose": "Install landing routes"},
            {"id": "releases", "purpose": "Release feeds and artifacts"},
            {"id": "store", "purpose": "Public SPA shell"},
        ],
        "required_routes": [
            {
                "route_id": "well-known-oauth",
                "path_pattern": "/.well-known/oauth-protected-resource*",
                "methods": ["GET", "HEAD"],
                "host_class": "well_known",
                "public": True,
                "must_not_404_or_redirect_for_probe": True,
                "authorization_forwarding": "none",
                "cache_behavior": "no_cache",
            },
            {
                "route_id": "mcp-v1",
                "path_pattern": "/mcp/v1",
                "equivalent_paths": ["/mcp/v1/"],
                "methods": ["POST", "OPTIONS"],
                "host_class": "mcp",
                "trailing_slash_no_redirect": True,
                "cors_preflight_supported": True,
                "authorization_forwarding": "restore_to_upstream",
                "cache_behavior": "standard",
            },
            {
                "route_id": "desktop-api",
                "path_pattern": "/api/desktop/",
                "methods": ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
                "host_class": "desktop_api",
                "cors_preflight_supported": True,
                "authorization_forwarding": "restore_to_upstream",
                "cache_behavior": "standard",
            },
            {
                "route_id": "api-v1-edge",
                "path_pattern": "/api/",
                "methods": ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
                "host_class": "store_api",
                "authorization_forwarding": "none",
                "cache_behavior": "standard",
            },
            {
                "route_id": "oauth-endpoints",
                "path_pattern": "/oauth/*",
                "methods": ["GET", "POST"],
                "host_class": "oauth",
                "authorization_forwarding": "none",
                "cache_behavior": "no_cache",
            },
            {
                "route_id": "install-routes",
                "path_pattern": "/install/*",
                "methods": ["GET", "HEAD"],
                "host_class": "install",
                "authorization_forwarding": "none",
                "cache_behavior": "standard",
            },
            {
                "route_id": "releases-routes",
                "path_pattern": "/releases*",
                "methods": ["GET", "HEAD"],
                "host_class": "releases",
                "authorization_forwarding": "none",
                "cache_behavior": "immutable_artifact",
            },
            {
                "route_id": "store-spa",
                "path_pattern": "/",
                "methods": ["GET", "HEAD"],
                "host_class": "store",
                "public": True,
                "authorization_forwarding": "none",
                "cache_behavior": "standard",
            },
        ],
        "authorization_boundary": {
            "default_action": "strip",
            "restore_paths": EXPECTED_RESTORE_PATHS,
            "strip_for_static_and_releases": True,
            "cookies_not_accepted_for_desktop_bearer": True,
            "internal_official_isolation": "basic_auth_plus_oidc_staff_only",
        },
        "log_redaction": {
            "access_log_format": "sage_no_query",
            "strip_query_string": True,
            "strip_authorization_header": True,
            "redact_query_keys": [
                "code",
                "state",
                "token",
                "return",
                "ticket",
                "access_token",
                "refresh_token",
                "id_token",
            ],
        },
        "cache_policy": {
            "latest_mac_json_no_cache": True,
            "releases_302_no_cache": True,
            "releases_artifacts_immutable": True,
            "well_known_no_cache": True,
            "forbid_location_level_add_header_override": True,
        },
        "cors_policy": {
            "options_preflight_paths": ["/mcp/v1", "/mcp/v1/", "/api/desktop/"],
            "allowed_methods": ["GET", "POST", "OPTIONS"],
            "allowed_headers": [
                "Authorization",
                "Content-Type",
                "X-Billing-Account",
                "X-Request-Id",
                "X-Sage-Desktop-Version",
                "Idempotency-Key",
            ],
            "max_age_seconds": 600,
        },
        "egress_policy": {
            "arbitrary_https_oauth_discovery_forbidden": True,
            "ssrf_protection": True,
        },
    }

    validator = build_validator(schema)
    assert list(validator.iter_errors(manifest)) == []
    assert manifest["authorization_boundary"]["restore_paths"] == EXPECTED_RESTORE_PATHS


def test_web_and_reverse_proxy_nginx_enforce_ingress_contract_and_dec_m2_15() -> None:
    for conf_path in (WEB_NGINX_CONF, REVERSE_PROXY_CONF):
        raw = _strip_comments(conf_path.read_text(encoding="utf-8"))
        # 1. Log redaction: sage_no_query strips query strings and Authorization
        log_match = re.search(r"log_format\s+sage_no_query\s+([^;]+);", raw)
        assert log_match is not None, f"{conf_path.name}: missing log_format sage_no_query"
        fmt = log_match.group(1)
        assert "$uri" in fmt
        assert "$request " not in fmt
        assert "$request_uri" not in fmt
        assert "$args" not in fmt
        assert "$query_string" not in fmt
        assert "$http_authorization" not in fmt
        assert re.search(r"access_log\s+\S+\s+sage_no_query;", raw), conf_path.name

        # 2. Well-known & release cache policy mapped at HTTP level (no location add_header)
        assert "map $uri $sage_cache_control" in raw, conf_path.name
        assert 'no-store, no-cache, must-revalidate' in raw, conf_path.name
        assert 'public, max-age=31536000, immutable' in raw, conf_path.name

        # 3. Server-level default Authorization strip & security headers
        outer = _strip_location_blocks(raw)
        assert 'proxy_set_header Authorization "";' in outer, conf_path.name
        for header_name in (
            "X-Content-Type-Options",
            "X-Frame-Options",
            "Referrer-Policy",
            "Content-Security-Policy",
            "Cache-Control $sage_cache_control",
        ):
            assert f"add_header {header_name}" in outer, f"{conf_path.name}: missing {header_name}"

        # 4. ZERO add_header inside ANY location block
        blocks = _parse_location_blocks(raw)
        restored: list[str] = []
        for header, body in blocks:
            assert "add_header" not in body, (
                f"{conf_path.name}: forbidden location-level add_header in `location {header}`"
            )
            if "proxy_set_header Authorization $http_authorization;" in body:
                restored.append(header)
                assert 'proxy_set_header Cookie "";' in body, (
                    f"{conf_path.name}: `location {header}` restores Authorization "
                    "without stripping Cookie"
                )
                assert "rewrite " not in body, (
                    f"{conf_path.name}: `location {header}` must not rewrite path (DEC-M2-15 #4)"
                )

        # 5. Exact 3 restore locations matching DEC-M2-15 #4
        assert sorted(restored) == sorted(
            ["^~ /api/desktop/", "= /mcp/v1", "^~ /mcp/v1/"]
        ), f"{conf_path.name}: unexpected restored locations: {restored}"

        # 6. Edge /api/ explicitly strips Authorization (never restores Bearer on /api/v1/*)
        api_blocks = [body for header, body in blocks if header == "/api/"]
        assert len(api_blocks) == 1, f"{conf_path.name}: missing location /api/"
        assert 'proxy_set_header Authorization "";' in api_blocks[0], conf_path.name
        assert "$http_authorization" not in api_blocks[0], conf_path.name

        # 7. Well-known probe location exists publicly without restoring Authorization
        wk_blocks = [
            body
            for header, body in blocks
            if "/.well-known/oauth-protected-resource" in header
        ]
        assert len(wk_blocks) == 1, f"{conf_path.name}: missing /.well-known location"
        assert "$http_authorization" not in wk_blocks[0], conf_path.name


def test_console_location_nginx_enforces_dec_m2_15_and_no_location_add_header() -> None:
    raw = _strip_comments(CONSOLE_LOC_CONF.read_text(encoding="utf-8"))
    blocks = _parse_location_blocks(raw)
    restored: list[str] = []
    for header, body in blocks:
        assert "add_header" not in body, (
            f"nginx-console-location.conf: forbidden add_header in `location {header}`"
        )
        if "proxy_set_header Authorization $http_authorization;" in body:
            restored.append(header)
            assert 'proxy_set_header Cookie "";' in body, header

    assert sorted(restored) == sorted(
        ["^~ /console/api/desktop/", "= /console/mcp/v1", "^~ /console/mcp/v1/"]
    )
    console_api = [body for header, body in blocks if header == "/console/api/"]
    assert len(console_api) == 1
    assert 'proxy_set_header Authorization "";' in console_api[0]


def test_web_nginx_preserves_unprivileged_8080_and_250m_upload_limit() -> None:
    raw = WEB_NGINX_CONF.read_text(encoding="utf-8")
    assert "listen 8080;" in raw
    assert "client_max_body_size 250m;" in raw
    assert "proxy_read_timeout 600s;" in raw


def test_frame_ancestors_defaults_to_none_across_nginx_and_proxy() -> None:
    web_nginx = WEB_NGINX_CONF.read_text(encoding="utf-8")
    reverse_proxy = REVERSE_PROXY_CONF.read_text(encoding="utf-8")
    assert 'frame-ancestors ${REM_WEB_FRAME_ANCESTORS};' in web_nginx
    assert "frame-ancestors 'none';" in reverse_proxy
    assert "frame-ancestors 'self'" not in reverse_proxy


def test_x_frame_options_conditional_on_allowlist_and_well_known_dedups_cache_control() -> None:
    web_nginx = _strip_comments(WEB_NGINX_CONF.read_text(encoding="utf-8"))
    reverse_proxy = _strip_comments(REVERSE_PROXY_CONF.read_text(encoding="utf-8"))
    assert 'map "${REM_WEB_FRAME_ANCESTORS}" $sage_x_frame_options' in web_nginx
    assert 'default "";' in web_nginx
    assert '"\'none\'" "DENY";' in web_nginx
    assert "add_header X-Frame-Options $sage_x_frame_options always;" in web_nginx

    for conf_name, raw in (
        (WEB_NGINX_CONF.name, web_nginx),
        (REVERSE_PROXY_CONF.name, reverse_proxy),
    ):
        wk_blocks = [
            body
            for header, body in _parse_location_blocks(raw)
            if "/.well-known/oauth-protected-resource" in header
        ]
        assert len(wk_blocks) == 1, conf_name
        assert "proxy_hide_header Cache-Control;" in wk_blocks[0], conf_name


def test_root_cutover_nginx_enforces_dec_m2_15_and_explicit_legacy_mappings() -> None:
    cutover_conf = _REPO_ROOT / "infra" / "nginx-root-cutover.conf"
    raw = _strip_comments(cutover_conf.read_text(encoding="utf-8"))
    server_level = _strip_location_blocks(raw)
    assert 'proxy_set_header Authorization "";' in server_level

    blocks = _parse_location_blocks(raw)
    restored: list[str] = []
    headers_seen: set[str] = set()
    for header, body in blocks:
        headers_seen.add(header)
        assert "add_header" not in body, (
            f"nginx-root-cutover.conf: forbidden add_header in `location {header}`"
        )
        if "proxy_set_header Authorization $http_authorization;" in body:
            restored.append(header)
            assert 'proxy_set_header Cookie "";' in body, header

    assert sorted(restored) == sorted(
        [
            "^~ /api/desktop/",
            "= /mcp/v1",
            "^~ /mcp/v1/",
            "^~ /console/api/desktop/",
            "= /console/mcp/v1",
            "^~ /console/mcp/v1/",
        ]
    )
    for api_header in ("/api/", "^~ /console/api/"):
        api_blocks = [body for header, body in blocks if header == api_header]
        assert len(api_blocks) == 1, api_header
        assert 'proxy_set_header Authorization "";' in api_blocks[0], api_header

    for required_loc in (
        "= /console",
        "^~ /console/",
        "= /works",
        "= /library",
        "= /toolbox",
        "= /admin/dashboard",
        "= /metrics",
    ):
        assert required_loc in headers_seen, f"missing explicit location {required_loc}"

    wk_blocks = [
        body for header, body in blocks if "/.well-known/oauth-protected-resource" in header
    ]
    assert len(wk_blocks) == 1
    assert "proxy_hide_header Cache-Control;" in wk_blocks[0]

