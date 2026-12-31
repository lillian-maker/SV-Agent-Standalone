from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from apps.api.tests.contracts.loader import build_validator, load_schema

INGRESS_SCHEMA_FILE = "docs/contracts/schemas/sage-ingress-routing-contract-v1.schema.json"
WEB_NGINX_CONF = _REPO_ROOT / "apps" / "web" / "nginx.conf"
REVERSE_PROXY_CONF = _REPO_ROOT / "infra" / "reverse-proxy.example.conf"
CONSOLE_LOC_CONF = _REPO_ROOT / "infra" / "nginx-console-location.conf"

EXPECTED_RESTORE_PATHS = ["/api/desktop/", "/mcp/v1", "/mcp/v1/"]
WEB_NGINX_RESTORE_PATHS = ["^~ /api/desktop/"]
MCP_NGINX_CONF = _REPO_ROOT / "infra" / "nginx-mcp.conf"
MCP_NGINX_RESTORE_PATHS = ["= /mcp/v1", "^~ /mcp/v1/"]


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


def _parse_server_blocks(text: str) -> list[str]:
    """Extract every top-level `server { ... }` block body."""
    blocks: list[str] = []
    for match in re.finditer(r"(?m)^\s*server\s*\{", text):
        depth = 1
        idx = match.end()
        start = idx
        while idx < len(text) and depth > 0:
            if text[idx] == "{":
                depth += 1
            elif text[idx] == "}":
                depth -= 1
            idx += 1
        blocks.append(text[start : idx - 1])
    return blocks


def _assert_common_server_security(raw: str, label: str, *, expected_restore: list[str]) -> list[tuple[str, str]]:
    log_match = re.search(r"log_format\s+sage_no_query\s+([^;]+);", raw)
    assert log_match is not None, f"{label}: missing log_format sage_no_query"
    fmt = log_match.group(1)
    uses_mapped_uri = "$sage_mcp_log_uri" in fmt and "map $uri $sage_mcp_log_uri" in raw
    assert uses_mapped_uri, f"{label}: must use map $uri $sage_mcp_log_uri in sage_no_query"
    assert "$uri" not in fmt, f"{label}: raw $uri forbidden in sage_no_query"
    assert "$request " not in fmt
    assert "$request_uri" not in fmt
    assert "$args" not in fmt
    assert "$query_string" not in fmt
    assert "$http_authorization" not in fmt
    assert re.search(r"access_log\s+\S+\s+sage_no_query;", raw), label

    assert "map $uri $sage_cache_control" in raw, label
    assert "no-store, no-cache, must-revalidate" in raw, label
    assert "public, max-age=31536000, immutable" in raw, label

    outer = _strip_location_blocks(raw)
    assert 'proxy_set_header Authorization "";' in outer, label
    for header_name in (
        "X-Content-Type-Options",
        "X-Frame-Options",
        "Referrer-Policy",
        "Strict-Transport-Security",
        "Content-Security-Policy",
        "Cache-Control $sage_cache_control",
    ):
        assert f"add_header {header_name}" in outer, f"{label}: missing {header_name}"

    blocks = _parse_location_blocks(raw)
    restored: list[str] = []
    for header, body in blocks:
        assert "add_header" not in body, (
            f"{label}: forbidden location-level add_header in `location {header}`"
        )
        if "proxy_set_header Authorization $http_authorization;" in body:
            restored.append(header)
            assert 'proxy_set_header Cookie "";' in body, (
                f"{label}: `location {header}` restores Authorization without stripping Cookie"
            )
            assert "rewrite " not in body, (
                f"{label}: `location {header}` must not rewrite path (DEC-M2-15 #4)"
            )

    assert sorted(restored) == sorted(expected_restore), (
        f"{label}: unexpected restored locations: {restored} != {expected_restore}"
    )
    return blocks


def test_web_and_reverse_proxy_nginx_enforce_dual_origin_isolation_and_dec_m2_15() -> None:
    web_raw = _strip_comments(WEB_NGINX_CONF.read_text(encoding="utf-8"))
    mcp_raw = _strip_comments(MCP_NGINX_CONF.read_text(encoding="utf-8"))
    rp_raw = _strip_comments(REVERSE_PROXY_CONF.read_text(encoding="utf-8"))

    # 1. Web origin container config (apps/web/nginx.conf)
    web_blocks = _assert_common_server_security(
        web_raw, WEB_NGINX_CONF.name, expected_restore=WEB_NGINX_RESTORE_PATHS
    )
    _assert_web_origin_rules(web_blocks, web_raw, WEB_NGINX_CONF.name)

    # 2. Dedicated MCP origin container config (infra/nginx-mcp.conf)
    mcp_blocks = _assert_common_server_security(
        mcp_raw, MCP_NGINX_CONF.name, expected_restore=MCP_NGINX_RESTORE_PATHS
    )
    _assert_mcp_origin_rules(mcp_blocks, mcp_raw, MCP_NGINX_CONF.name)

    # 3. Host reverse-proxy example splits web and MCP into two separate server blocks.
    rp_prefix = rp_raw.split("server {", 1)[0]
    servers = _parse_server_blocks(rp_raw)
    assert len(servers) >= 3, "reverse-proxy.example.conf must define HTTP redirect, web HTTPS, and MCP HTTPS server blocks"
    web_srv = next(s for s in servers if "location /api/" in s)
    mcp_srv = next(s for s in servers if "location = /mcp/v1" in s and "location /api/" not in s)
    assert web_srv is not mcp_srv

    rp_web_blocks = _assert_common_server_security(
        rp_prefix + web_srv, "reverse-proxy.example.conf[web]", expected_restore=WEB_NGINX_RESTORE_PATHS
    )
    _assert_web_origin_rules(rp_web_blocks, web_srv, "reverse-proxy.example.conf[web]")

    rp_mcp_blocks = _assert_common_server_security(
        rp_prefix + mcp_srv, "reverse-proxy.example.conf[mcp]", expected_restore=MCP_NGINX_RESTORE_PATHS
    )
    _assert_mcp_origin_rules(rp_mcp_blocks, mcp_srv, "reverse-proxy.example.conf[mcp]")


def _assert_web_origin_rules(
    blocks: list[tuple[str, str]],
    raw: str,
    label: str,
) -> None:
    # Edge /api/ explicitly strips Authorization and stays on a tight body cap (16m).
    api_blocks = [body for header, body in blocks if header == "/api/"]
    assert len(api_blocks) == 1, f"{label}: missing location /api/"
    assert 'proxy_set_header Authorization "";' in api_blocks[0], label
    assert "$http_authorization" not in api_blocks[0], label

    # Server-level body cap must be tight (16m), NOT 250m globally.
    outer = _strip_location_blocks(raw)
    assert "client_max_body_size 16m;" in outer, f"{label}: expected tight server-level 16m limit"
    assert "client_max_body_size 250m;" not in outer, f"{label}: 250m must NOT be global"

    # ONLY the direct-upload PUT content location allows 250m and disables request buffering.
    blocks_250m = [header for header, body in blocks if "client_max_body_size 250m;" in body]
    assert blocks_250m == ["~ ^/api/v1/uploads/[^/]+/content$"], (
        f"{label}: 250m allowed only on direct upload content location, got {blocks_250m}"
    )
    upload_body = next(body for header, body in blocks if header == blocks_250m[0])
    assert "proxy_request_buffering off;" in upload_body, label
    assert 'proxy_set_header Authorization "";' in upload_body, label

    # SSE stream location must disable proxy buffering & caching & gzip without location add_header.
    sse_blocks = [
        body for header, body in blocks if "events/stream" in header
    ]
    assert len(sse_blocks) == 1, f"{label}: missing SSE unbuffered location"
    assert "proxy_buffering off;" in sse_blocks[0], label
    assert "proxy_cache off;" in sse_blocks[0], label
    assert "proxy_read_timeout 360s;" in sse_blocks[0], label
    assert 'proxy_set_header Authorization "";' in sse_blocks[0], label

    # Web origin MUST block all /mcp/v1 and /mcp/ paths with 404.
    for mcp_hdr in ("= /mcp/v1", "^~ /mcp/v1/", "^~ /mcp/"):
        matching = [body for header, body in blocks if header == mcp_hdr]
        assert len(matching) == 1 and "return 404;" in matching[0], (
            f"{label}: web origin must return 404 on {mcp_hdr}"
        )
    if label == WEB_NGINX_CONF.name:
        for console_mcp_hdr in ("= /console/mcp/v1", "^~ /console/mcp/v1/", "^~ /console/mcp/"):
            matching = [body for header, body in blocks if header == console_mcp_hdr]
            assert len(matching) == 1 and "return 404;" in matching[0], (
                f"{label}: web origin must return 404 on {console_mcp_hdr}"
            )

    # Well-known probe exists publicly without restoring Authorization.
    wk_blocks = [
        body for header, body in blocks if "/.well-known/oauth-protected-resource" in header
    ]
    assert len(wk_blocks) == 1, f"{label}: missing /.well-known location"
    assert "$http_authorization" not in wk_blocks[0], label


def _assert_mcp_origin_rules(
    blocks: list[tuple[str, str]],
    raw: str,
    label: str,
) -> None:
    assert "mcp_origin_blocked" in raw, f"{label}: missing browser Origin blocking map"
    for mcp_hdr in ("= /mcp/v1", "^~ /mcp/v1/"):
        matching = [body for header, body in blocks if header == mcp_hdr]
        assert len(matching) == 1, f"{label}: missing {mcp_hdr}"
        body = matching[0]
        assert "if ($mcp_origin_blocked = 1)" in body and "return 403;" in body, label
        assert "proxy_hide_header Access-Control-Allow-Origin;" in body, label
        assert "proxy_hide_header Access-Control-Allow-Methods;" in body, label
        assert "proxy_hide_header Access-Control-Allow-Headers;" in body, label
    # Everything else on MCP origin (including /api/*, /ops/, /) must 404.
    fallback = [body for header, body in blocks if header == "/"]
    assert len(fallback) == 1 and "return 404;" in fallback[0], label
    wk_blocks = [
        body for header, body in blocks if "/.well-known/oauth-protected-resource" in header
    ]
    assert len(wk_blocks) == 1, f"{label}: missing /.well-known location"
    assert "$http_authorization" not in wk_blocks[0], label


def _discover_infra_sage_log_confs() -> list[Path]:
    confs = sorted(
        p
        for p in (_REPO_ROOT / "infra").glob("*.conf")
        if re.search(
            r"\blog_format\s+sage_no_query\b",
            _strip_comments(p.read_text(encoding="utf-8")),
        )
    )
    assert {p.name for p in confs} >= {
        "nginx-mcp.conf",
        "reverse-proxy.example.conf",
        "nginx-root-cutover.conf",
    }
    return confs


@pytest.mark.parametrize(
    "conf_path",
    [*_discover_infra_sage_log_confs(), WEB_NGINX_CONF],
    ids=lambda p: p.name,
)
def test_mcp_nginx_masks_deliverable_token_in_access_log(conf_path: Path) -> None:
    raw = _strip_comments(conf_path.read_text(encoding="utf-8"))
    map_match = re.search(
        r"map\s+\$uri\s+\$sage_mcp_log_uri\s*\{(.*?)\}",
        raw,
        flags=re.DOTALL,
    )
    assert map_match is not None, f"{conf_path.name}: missing map $uri $sage_mcp_log_uri"
    map_body = map_match.group(1)
    assert "default $uri;" in map_body, conf_path.name

    rule_match = re.search(
        r'~(\S+)\s+"([^"]+)";',
        map_body,
    )
    assert rule_match is not None, f"{conf_path.name}: missing redaction regex rule in map"
    py_pattern, nginx_repl = rule_match.group(1), rule_match.group(2)
    py_repl = re.sub(r"\$(\d+)", r"\\g<\1>", nginx_repl)

    for sample in (
        "/mcp/v1/deliverables/v1.AAA.BBB/video",
        "/console/mcp/v1/deliverables/v1.AAA.BBB",
    ):
        redacted = re.sub(py_pattern, py_repl, sample)
        assert "v1.AAA" not in redacted, f"{conf_path.name}: {sample} -> {redacted}"
        assert "BBB" not in redacted, f"{conf_path.name}: {sample} -> {redacted}"
        assert "[REDACTED]" in redacted, f"{conf_path.name}: {sample} -> {redacted}"
    assert re.sub(py_pattern, py_repl, "/mcp/v1") == "/mcp/v1", conf_path.name

    log_match = re.search(r"log_format\s+sage_no_query\s+([^;]+);", raw)
    assert log_match is not None, conf_path.name
    fmt = log_match.group(1)
    assert "$sage_mcp_log_uri" in fmt, conf_path.name
    assert "$uri" not in fmt, conf_path.name
    assert "$request_uri" not in fmt, conf_path.name
    assert "$args" not in fmt, conf_path.name


def test_console_location_nginx_enforces_dec_m2_15_and_no_location_add_header() -> None:
    raw_with_comments = CONSOLE_LOC_CONF.read_text(encoding="utf-8")
    assert "$sage_mcp_log_uri" in raw_with_comments
    assert "sage_no_query" in raw_with_comments
    raw = _strip_comments(raw_with_comments)
    blocks = _parse_location_blocks(raw)
    restored: list[str] = []
    for header, body in blocks:
        assert "add_header" not in body, (
            f"nginx-console-location.conf: forbidden add_header in `location {header}`"
        )
        if "proxy_set_header Authorization $http_authorization;" in body:
            restored.append(header)
            assert 'proxy_set_header Cookie "";' in body, header

    assert sorted(restored) == sorted(["^~ /console/api/desktop/"])
    assert "MCP 走独立源（ADR 0019）" in raw_with_comments
    for mcp_hdr in ("= /console/mcp/v1", "^~ /console/mcp/v1/"):
        matching = [body for header, body in blocks if header == mcp_hdr]
        assert len(matching) == 1, f"nginx-console-location.conf: missing {mcp_hdr}"
        assert "return 404;" in matching[0], mcp_hdr
        assert "proxy_pass" not in matching[0], mcp_hdr
    console_api = [body for header, body in blocks if header == "/console/api/"]
    assert len(console_api) == 1
    assert 'proxy_set_header Authorization "";' in console_api[0]


def test_web_nginx_preserves_unprivileged_8080_tight_default_and_250m_upload_only() -> None:
    raw = _strip_comments(WEB_NGINX_CONF.read_text(encoding="utf-8"))
    assert "listen 8080;" in raw
    assert "client_max_body_size 16m;" in _strip_location_blocks(raw)
    assert "client_max_body_size 250m;" in raw
    assert "proxy_read_timeout 600s;" in raw
    # Real-IP ACL must be included for /ops/ and /embed/ allowlist must be closed.
    assert "include /etc/nginx/conf.d/ops-realip.inc;" in raw
    assert "include /etc/nginx/conf.d/ops-allow.inc;" in raw
    assert "location ~ ^/embed/(review|timeline-diff|media-upload|assets)$" in raw
    assert "return 302 /ops/embed/$1$is_args$args;" in raw
    assert "absolute_redirect off;" in raw


def test_frame_ancestors_defaults_to_none_across_nginx_and_proxy() -> None:
    web_nginx = WEB_NGINX_CONF.read_text(encoding="utf-8")
    mcp_nginx = MCP_NGINX_CONF.read_text(encoding="utf-8")
    reverse_proxy = REVERSE_PROXY_CONF.read_text(encoding="utf-8")
    assert "frame-ancestors ${REM_WEB_FRAME_ANCESTORS};" in web_nginx
    assert "frame-ancestors 'none';" in mcp_nginx
    assert "frame-ancestors 'none';" in reverse_proxy
    assert "frame-ancestors 'self'" not in reverse_proxy


def test_x_frame_options_conditional_on_allowlist_and_well_known_dedups_cache_control() -> None:
    web_nginx = _strip_comments(WEB_NGINX_CONF.read_text(encoding="utf-8"))
    mcp_nginx = _strip_comments(MCP_NGINX_CONF.read_text(encoding="utf-8"))
    reverse_proxy = _strip_comments(REVERSE_PROXY_CONF.read_text(encoding="utf-8"))
    assert 'map "${REM_WEB_FRAME_ANCESTORS}" $sage_x_frame_options' in web_nginx
    assert 'default "";' in web_nginx
    assert '"\'none\'" "DENY";' in web_nginx
    assert "add_header X-Frame-Options $sage_x_frame_options always;" in web_nginx

    for conf_name, raw, expected_count in (
        (WEB_NGINX_CONF.name, web_nginx, 1),
        (MCP_NGINX_CONF.name, mcp_nginx, 1),
        (REVERSE_PROXY_CONF.name, reverse_proxy, 2),
    ):
        wk_blocks = [
            body
            for header, body in _parse_location_blocks(raw)
            if "/.well-known/oauth-protected-resource" in header
        ]
        assert len(wk_blocks) == expected_count, conf_name
        for block in wk_blocks:
            assert "proxy_hide_header Cache-Control;" in block, conf_name


def test_root_cutover_nginx_enforces_dec_m2_15_and_explicit_legacy_mappings() -> None:
    cutover_conf = _REPO_ROOT / "infra" / "nginx-root-cutover.conf"
    raw_with_comments = cutover_conf.read_text(encoding="utf-8")
    assert "MCP 走独立源（ADR 0019）" in raw_with_comments
    raw = _strip_comments(raw_with_comments)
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
            "^~ /console/api/desktop/",
        ]
    )
    for mcp_hdr in ("= /mcp/v1", "^~ /mcp/v1/", "= /console/mcp/v1", "^~ /console/mcp/v1/"):
        matching = [body for header, body in blocks if header == mcp_hdr]
        assert len(matching) == 1, f"nginx-root-cutover.conf: missing {mcp_hdr}"
        assert "return 404;" in matching[0], mcp_hdr
        assert "proxy_pass" not in matching[0], mcp_hdr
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


def test_web_dockerfile_builds_studio_without_mocks_or_placeholder() -> None:
    dockerfile = (_REPO_ROOT / "apps" / "web" / "Dockerfile").read_text(encoding="utf-8")
    assert "infra/studio-placeholder/index.html" not in dockerfile
    assert "COPY apps/studio/package.json apps/studio/package-lock.json" in dockerfile
    assert "VITE_USE_MOCKS=false" in dockerfile
    assert "COPY config/product-identity.json /workspace/config/product-identity.json" in dockerfile
    assert "/workspace/apps/studio/dist" in dockerfile
    assert "/workspace/apps/web/dist" in dockerfile
    assert "/usr/share/nginx/html/ops" in dockerfile


def test_web_nginx_studio_routing_and_cache_policy() -> None:
    raw = _strip_comments(WEB_NGINX_CONF.read_text(encoding="utf-8"))
    blocks = _parse_location_blocks(raw)

    studio_assets = [body for header, body in blocks if header == "^~ /_studio/"]
    assert len(studio_assets) == 1, "missing location ^~ /_studio/"
    assert "try_files $uri =404;" in studio_assets[0]
    assert "add_header" not in studio_assets[0]

    root_blocks = [body for header, body in blocks if header == "/"]
    assert len(root_blocks) == 1, "missing location /"
    assert "try_files $uri /index.html;" in root_blocks[0]
    assert "$uri/" not in root_blocks[0]
    assert "add_header" not in root_blocks[0]

    cache_map_match = re.search(
        r"map\s+\$uri\s+\$sage_cache_control\s*\{(.*?)\}",
        raw,
        flags=re.DOTALL,
    )
    assert cache_map_match is not None
    cache_map = cache_map_match.group(1)
    assert '/index.html "no-store, no-cache, must-revalidate";' in cache_map
    assert '/ops/index.html "no-store, no-cache, must-revalidate";' in cache_map
    assert '~^/_studio/ "public, max-age=31536000, immutable";' in cache_map
    assert '~^/ops/assets/ "public, max-age=31536000, immutable";' in cache_map


def test_secondary_proxies_preserve_trusted_forwarded_proto() -> None:
    """F-ACC-R1-001: secondary proxies must never blindly overwrite X-Forwarded-Proto with $scheme."""
    targets = (
        (WEB_NGINX_CONF, "$sage_forwarded_proto", "/etc/nginx/conf.d/proto-trust.inc"),
        (MCP_NGINX_CONF, "$mcp_forwarded_proto", "/etc/nginx/conf.d/mcp-proto-trust.inc"),
        (_REPO_ROOT / "infra" / "nginx-root-cutover.conf", "$sage_forwarded_proto", None),
    )
    for path, expected_var, include_file in targets:
        raw = _strip_comments(path.read_text(encoding="utf-8"))
        assert "X-Forwarded-Proto $scheme;" not in raw, (
            f"{path.name} still hardcodes X-Forwarded-Proto $scheme;"
        )
        assert "X-Forwarded-Proto $http_x_forwarded_proto;" not in raw, (
            f"{path.name} unconditionally trusts client X-Forwarded-Proto"
        )
        assert f"X-Forwarded-Proto {expected_var};" in raw, (
            f"{path.name} must forward {expected_var}"
        )
        if include_file is not None:
            assert f"include {include_file};" in raw, (
                f"{path.name} must include {include_file}"
            )


