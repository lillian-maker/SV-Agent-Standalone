import ast
import hashlib
import hmac
import importlib
import time
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi import APIRouter
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from app.adapters.db.tenant_guard import tenant_scope
from app.api.account_context import get_account_context
from app.api.auth import _require_ticket_account_context
from app.domain.tenancy import AccountContext
from app.main import create_app
from app.settings import settings

_AUTH_TOKEN = "unit-access-token-primary"
_PREV_AUTH_TOKEN = "unit-access-token-previous"
_WRITE_TOKEN = "unit-settings-write-token"
_PREV_WRITE_TOKEN = "unit-settings-write-previous"
_FERNET_KEY = "MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="
_HASH_KEY = "unit-test-identity-hash-key-32bytes!!"
_TICKET_SECRET = _AUTH_TOKEN
_OIDC_ISSUER = "https://auth.sage.test"
_OIDC_JWKS_URI = "https://auth.sage.test/.well-known/jwks.json"
_OIDC_AUDIENCE = "sage-desktop-api"
_TEST_TENANT_ID = UUID("11111111-1111-4111-8111-111111111111")

_MEDIA_RESOURCE_PATHS = [
    f"/api/v1/scripts/{uuid4()}/versions/{uuid4()}/export",
    f"/api/v1/video-projects/{uuid4()}/artifact",
    f"/api/v1/video-projects/{uuid4()}/review/bundle",
    f"/api/v1/video-projects/{uuid4()}/assets/{uuid4()}/file",
    "/api/v1/video-projects/motion-references/sample-ref.mp4",
    f"/api/v1/video-generations/{uuid4()}/artifact",
]


def _cookie_name(path: str) -> str:
    return f"sv_rt_{hashlib.sha256(path.encode('utf-8')).hexdigest()[:8]}"


def _forge_ticket(
    path: str,
    *,
    access_token: str,
    exp: int,
    iat: int | None = None,
    nonce: str = "abc123",
    tenant_id: UUID = _TEST_TENANT_ID,
) -> str:
    key = hmac.new(
        access_token.encode("utf-8"),
        b"sv-agent:resource-ticket:v3",
        hashlib.sha256,
    ).digest()
    issued_at = exp - 120 if iat is None else iat
    path_digest = hashlib.sha256(path.encode("utf-8")).hexdigest()
    payload = f"v3.{exp}.{issued_at}.{nonce}.{tenant_id}.-.-.{path_digest}"
    sig = hmac.new(key, payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def _forge_legacy_v2_ticket(
    path: str,
    *,
    access_token: str,
    exp: int,
    nonce: str = "abc123",
    tenant_id: UUID = _TEST_TENANT_ID,
) -> str:
    key = hmac.new(
        access_token.encode("utf-8"),
        b"sv-agent:resource-ticket:v2",
        hashlib.sha256,
    ).digest()
    path_digest = hashlib.sha256(path.encode("utf-8")).hexdigest()
    payload = f"v2.{exp}.{nonce}.{tenant_id}.{path_digest}"
    sig = hmac.new(key, payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def _forge_legacy_v1_ticket(
    path: str,
    *,
    access_token: str,
    exp: int,
    nonce: str = "abc123",
) -> str:
    key = hmac.new(
        access_token.encode("utf-8"),
        b"sv-agent:resource-ticket:v1",
        hashlib.sha256,
    ).digest()
    path_digest = hashlib.sha256(path.encode("utf-8")).hexdigest()
    payload = f"v1.{exp}.{nonce}.{path_digest}"
    sig = hmac.new(key, payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def _override_unit_account_context(app: object, tenant_id: UUID = _TEST_TENANT_ID) -> None:
    async def _fake_account_context() -> AsyncIterator[AccountContext]:
        ctx = AccountContext(
            tenant_id=tenant_id,
            tenant_kind="organization",
            tenant_name="Unit Test Tenant",
            role="owner",
            account_id=None,
            user_id=None,
            auth_source="access_token_map",
        )
        with tenant_scope(tenant_id):
            yield ctx

    app.dependency_overrides[get_account_context] = _fake_account_context  # type: ignore[attr-defined]
    app.dependency_overrides[_require_ticket_account_context] = _fake_account_context  # type: ignore[attr-defined]


def _sample_path(template: str) -> str:
    path = template
    path = path.replace("{product_id}", str(uuid4()))
    path = path.replace("{fact_id}", str(uuid4()))
    path = path.replace("{job_id}", str(uuid4()))
    path = path.replace("{script_id}", str(uuid4()))
    path = path.replace("{version_id}", str(uuid4()))
    path = path.replace("{storyboard_id}", str(uuid4()))
    path = path.replace("{task_id}", str(uuid4()))
    path = path.replace("{generation_id}", str(uuid4()))
    path = path.replace("{project_id}", str(uuid4()))
    path = path.replace("{asset_id}", str(uuid4()))
    path = path.replace("{shot_id}", str(uuid4()))
    path = path.replace("{upload_id}", str(uuid4()))
    path = path.replace("{gate_key}", "script_review")
    path = path.replace("{provider_key}", "openai")
    path = path.replace("{download_token}", "sample-token")
    path = path.replace("{filename}", "sample.mp4")
    return path


def _configure_nonprod(
    monkeypatch: pytest.MonkeyPatch,
    *,
    break_glass: bool = True,
) -> None:
    monkeypatch.setattr(settings, "environment", "test")
    monkeypatch.setattr(settings, "break_glass_access_enabled", break_glass)
    monkeypatch.setattr(settings, "identity_hash_key", SecretStr(_HASH_KEY))
    monkeypatch.setattr(settings, "resource_ticket_secret", SecretStr(_TICKET_SECRET))
    monkeypatch.setattr(settings, "resource_ticket_secret_previous", None)
    monkeypatch.setattr(settings, "sage_desktop_oidc_issuer", _OIDC_ISSUER)
    monkeypatch.setattr(settings, "sage_desktop_oidc_jwks_uri", _OIDC_JWKS_URI)
    monkeypatch.setattr(settings, "sage_desktop_oidc_audience", _OIDC_AUDIENCE)
    monkeypatch.setattr(settings, "access_token", SecretStr(_AUTH_TOKEN))
    monkeypatch.setattr(settings, "access_token_previous", None)
    monkeypatch.setattr(settings, "access_token_tenant_id", str(_TEST_TENANT_ID))
    monkeypatch.setattr(settings, "access_token_tenant_map", None)
    monkeypatch.setattr(settings, "settings_write_token", SecretStr(_WRITE_TOKEN))
    monkeypatch.setattr(settings, "settings_write_token_previous", None)
    monkeypatch.setattr(settings, "credential_encryption_key", SecretStr(_FERNET_KEY))
    monkeypatch.setattr(settings, "metrics_scrape_token", SecretStr("unit-metrics-scrape-token"))
    monkeypatch.setattr(settings, "redis_url", "redis://:unit-redis-pass@localhost:56379/0")
    monkeypatch.setattr(settings, "media_ticket_ttl_seconds", 120)


def _iter_http_routes(routes: object, prefix: str = "") -> list[tuple[str, set[str]]]:
    collected: list[tuple[str, set[str]]] = []
    for route in routes:  # type: ignore[attr-defined]
        original_router = getattr(route, "original_router", None)
        if original_router is not None:
            include_ctx = getattr(route, "include_context", None)
            nested_prefix = prefix + (getattr(include_ctx, "prefix", "") or "")
            collected.extend(_iter_http_routes(original_router.routes, nested_prefix))
            continue
        nested = getattr(route, "routes", None)
        if nested is not None:
            collected.extend(_iter_http_routes(nested, prefix))
            continue
        path = getattr(route, "path", None)
        methods = getattr(route, "methods", None)
        if path and methods:
            collected.append((prefix + path, set(methods)))
    return collected


async def test_all_registered_routes_plus_dynamic_probe_reject_unauthenticated_requests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_nonprod(monkeypatch, break_glass=False)
    app = create_app()

    probe_router = APIRouter()

    @probe_router.get("/api/v1/_test_unprotected_probe")
    async def _probe() -> dict[str, bool]:
        return {"exposed": True}

    app.include_router(probe_router)

    exempt = {
        ("GET", "/health/live"),
        ("HEAD", "/health/live"),
        ("GET", "/health/ready"),
        ("HEAD", "/health/ready"),
        ("GET", "/.well-known/oauth-protected-resource"),
        ("HEAD", "/.well-known/oauth-protected-resource"),
        ("GET", "/.well-known/oauth-protected-resource/{subpath:path}"),
        ("HEAD", "/.well-known/oauth-protected-resource/{subpath:path}"),
        ("GET", "/api/v1/auth/login"),
        ("HEAD", "/api/v1/auth/login"),
        ("GET", "/api/v1/auth/callback"),
        ("HEAD", "/api/v1/auth/callback"),
        ("POST", "/api/v1/auth/exchange"),
    }
    sage_envelope_routes = {
        ("POST", "/mcp/v1"),
        ("POST", "/mcp/v1/"),
        ("GET", "/mcp/v1/deliverables/{download_token}"),
    }
    signature_self_guarded_routes = {
        ("PUT", "/api/v1/uploads/{upload_id}/content"),
    }
    framework_docs = {"/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"}

    checked = 0
    all_routes = _iter_http_routes(app.routes)
    exempt_seen = 0
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for path, methods in all_routes:
            if path in framework_docs:
                continue
            target = _sample_path(path)
            for method in sorted(methods):
                if method == "OPTIONS":
                    continue
                if (method, path) in exempt:
                    exempt_seen += 1
                    continue
                if (method, path) in signature_self_guarded_routes:
                    # HMAC-signed direct upload PUT bypasses Bearer/Cookie middleware;
                    # verify it is still unreachable via /api/desktop/v1/ alias (403).
                    checked += 1
                    res_alias = await client.request(method, f"/api/desktop{target[len('/api'):]}")
                    assert res_alias.status_code == 403
                    assert res_alias.json()["error"]["code"] == "FORBIDDEN"
                    continue
                checked += 1
                res_missing = await client.request(method, target)
                assert res_missing.status_code in {401, 403}, (
                    f"{method} {path} accepted missing auth: {res_missing.status_code}"
                )
                expected_ct = (
                    "application/json"
                    if (method, path) in sage_envelope_routes
                    else "application/problem+json"
                )
                assert res_missing.headers.get("content-type") == expected_ct
                assert _AUTH_TOKEN not in res_missing.text

                wrong = "wrong-secret-token-value"
                res_wrong = await client.request(
                    method, target, headers={"X-Access-Token": wrong}
                )
                assert res_wrong.status_code in {401, 403}, (
                    f"{method} {path} accepted wrong token: {res_wrong.status_code}"
                )
                assert wrong not in res_wrong.text
                assert _AUTH_TOKEN not in res_wrong.text

                res_query = await client.request(
                    method,
                    f"{target}?access_token={_AUTH_TOKEN}&token={_AUTH_TOKEN}",
                )
                assert res_query.status_code in {401, 403}, (
                    f"{method} {path} accepted query token: {res_query.status_code}"
                )
                assert _AUTH_TOKEN not in res_query.text

    # 2 exempt health endpoints + 4 public RFC 9728 /.well-known/oauth-protected-resource probes (GET/HEAD x 2)
    # + 3 public/ticket web auth routes (GET login, GET callback, POST exchange) = 9.
    # 127 declared routes in ROUTE_AUTH_POLICIES (90 desktop/both + 37 web-only)
    # + 2 /mcp/v1 (no-slash + slash) + 1 /mcp/v1/deliverables/{download_token} + 1 /metrics (self-guarded)
    # + 1 PUT /api/v1/uploads/{upload_id}/content (HMAC self-guarded) + 1 dynamic probe = 133.
    assert exempt_seen == 9
    # 155 declared routes in ROUTE_AUTH_POLICIES + 2 /mcp/v1 + 1 /mcp/v1/deliverables/{download_token}
    # + 1 /metrics + 1 PUT /api/v1/uploads/{upload_id}/content + 1 dynamic probe = 161.
    assert checked == 162

    # OBS-03 / F-ACC-R2-004 strengthening: unauthenticated POST /mcp/v1, /mcp/v1/, and
    # GET /mcp/v1/deliverables/{download_token} MUST return 401 even when the database
    # dependency raises immediately (auth before DB lookup).
    from collections.abc import AsyncIterator

    from sqlalchemy.exc import OperationalError

    from app.adapters.db.session import get_db_session

    async def _broken_db() -> AsyncIterator[object]:
        raise OperationalError("SELECT 1", {}, RuntimeError("db unavailable"))
        yield  # pragma: no cover

    app.dependency_overrides[get_db_session] = _broken_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            for mcp_path in ("/mcp/v1", "/mcp/v1/"):
                res_mcp = await client.post(
                    mcp_path,
                    json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                )
                assert res_mcp.status_code == 401
                assert res_mcp.headers.get("content-type") == "application/json"
                assert res_mcp.json() == {"state": "refused", "code": "desktop-bearer-required"}

            res_deliv = await client.get("/mcp/v1/deliverables/sample-download-token")
            assert res_deliv.status_code == 401
            assert res_deliv.headers.get("content-type") == "application/json"
            assert res_deliv.json() == {"state": "refused", "code": "desktop-bearer-required"}
    finally:
        app.dependency_overrides.pop(get_db_session, None)


@pytest.mark.parametrize(
    "missing_field,value",
    [
        ("credential_encryption_key", None),
        ("credential_encryption_key", SecretStr("   ")),
        ("identity_hash_key", None),
        ("identity_hash_key", SecretStr("   ")),
        ("resource_ticket_secret", None),
        ("resource_ticket_secret", SecretStr("   ")),
        ("metrics_scrape_token", None),
        ("metrics_scrape_token", SecretStr("   ")),
        ("redis_url", "redis://redis:6379/0"),
        ("sage_desktop_oidc_issuer", None),
        ("sage_desktop_oidc_issuer", "   "),
        ("sage_desktop_oidc_jwks_uri", None),
        ("sage_desktop_oidc_jwks_uri", "http://auth.sage.test/.well-known/jwks.json"),
        ("sage_desktop_oidc_jwks_uri", "https://dev-oidc:8090/.well-known/jwks.json"),
        ("sage_desktop_oidc_jwks_uri", "https://sub.dev-oidc/.well-known/jwks.json"),
        ("sage_desktop_oidc_audience", None),
        ("sage_desktop_oidc_audience", "   "),
        (
            "database_url",
            "postgresql+asyncpg://reverse_engineer_mode:local-development-only@db:5432/rem",
        ),
    ],
)
def test_production_startup_fails_closed_when_oidc_secret_missing_or_weak(
    monkeypatch: pytest.MonkeyPatch,
    missing_field: str,
    value: object,
) -> None:
    _configure_nonprod(monkeypatch, break_glass=False)
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(
        settings,
        "database_url",
        "postgresql+asyncpg://app:strong-prod-secret@db:5432/rem",
    )
    monkeypatch.setattr(settings, missing_field, value)

    with pytest.raises(RuntimeError):
        create_app()


@pytest.mark.parametrize(
    "missing_field,value",
    [
        ("access_token", None),
        ("access_token", SecretStr("   ")),
        ("access_token_tenant_id", None),
        ("access_token_tenant_id", "   "),
        ("settings_write_token", None),
        ("settings_write_token", SecretStr("   ")),
        ("credential_encryption_key", None),
        ("credential_encryption_key", SecretStr("   ")),
        ("identity_hash_key", None),
        ("identity_hash_key", SecretStr("   ")),
        ("resource_ticket_secret", None),
        ("resource_ticket_secret", SecretStr("   ")),
        ("metrics_scrape_token", None),
        ("metrics_scrape_token", SecretStr("   ")),
        ("redis_url", "redis://redis:6379/0"),
        (
            "database_url",
            "postgresql+asyncpg://reverse_engineer_mode:local-development-only@db:5432/rem",
        ),
    ],
)
def test_production_startup_fails_closed_when_secret_missing_or_weak(
    monkeypatch: pytest.MonkeyPatch,
    missing_field: str,
    value: object,
) -> None:
    _configure_nonprod(monkeypatch, break_glass=True)
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(
        settings,
        "database_url",
        "postgresql+asyncpg://app:strong-prod-secret@db:5432/rem",
    )
    monkeypatch.setattr(settings, missing_field, value)

    with pytest.raises(RuntimeError):
        create_app()


@pytest.mark.parametrize("env_name", ["development", "test"])
@pytest.mark.parametrize("blank_token", [None, SecretStr(""), SecretStr("   ")])
async def test_settings_write_endpoints_fail_closed_when_token_blank(
    monkeypatch: pytest.MonkeyPatch,
    env_name: str,
    blank_token: SecretStr | None,
) -> None:
    _configure_nonprod(monkeypatch)
    monkeypatch.setattr(settings, "environment", env_name)
    monkeypatch.setattr(settings, "settings_write_token", blank_token)
    app = create_app()
    _override_unit_account_context(app)

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"X-Access-Token": _AUTH_TOKEN},
    ) as client:
        for method, path in [
            ("PUT", "/api/v1/settings/providers/openai"),
            ("DELETE", "/api/v1/settings/providers/openai"),
            ("POST", "/api/v1/settings/providers/openai/test"),
        ]:
            resp = await client.request(method, path, headers={"X-Settings-Token": ""})
            assert resp.status_code == 403
            assert resp.json()["code"] == "SETTINGS_WRITE_FORBIDDEN"


async def test_previous_token_slot_allows_zero_downtime_rotation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_nonprod(monkeypatch)
    monkeypatch.setattr(settings, "access_token_previous", SecretStr(_PREV_AUTH_TOKEN))
    monkeypatch.setattr(
        settings, "settings_write_token_previous", SecretStr(_PREV_WRITE_TOKEN)
    )
    app = create_app()
    probe = APIRouter()

    @probe.get("/api/v1/_rotation_probe")
    async def _rotation_probe() -> dict[str, bool]:
        return {"ok": True}

    app.include_router(probe)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_new = await client.get(
            "/api/v1/_rotation_probe", headers={"X-Access-Token": _AUTH_TOKEN}
        )
        r_old = await client.get(
            "/api/v1/_rotation_probe", headers={"X-Access-Token": _PREV_AUTH_TOKEN}
        )
        r_bad = await client.get(
            "/api/v1/_rotation_probe", headers={"X-Access-Token": "invalid"}
        )
        assert r_new.status_code == 200
        assert r_old.status_code == 200
        assert r_bad.status_code == 401


def test_token_comparisons_use_hmac_compare_digest_only() -> None:
    api_dir = Path(__file__).parents[2] / "app" / "api"
    targets = [api_dir / "auth.py", api_dir / "routes" / "provider_settings.py"]
    found_compare_digest = False
    for path in targets:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "compare_digest"
            ):
                found_compare_digest = True
            if isinstance(node, ast.Compare):
                src = ast.unparse(node)
                if any(
                    name in src
                    for name in ("settings_token", "access_token", "write_token")
                ) and any(isinstance(op, (ast.Eq, ast.NotEq)) for op in node.ops):
                    raise AssertionError(f"Non-constant-time token compare in {path}: {src}")
    assert found_compare_digest is True


async def test_production_disables_docs_and_openapi(monkeypatch: pytest.MonkeyPatch) -> None:
    _configure_nonprod(monkeypatch)
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(
        settings,
        "database_url",
        "postgresql+asyncpg://app:strong-prod-secret@db:5432/rem",
    )
    app = create_app()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for path in ("/docs", "/redoc", "/openapi.json"):
            assert (await client.get(path)).status_code == 404
            assert (
                await client.get(path, headers={"X-Access-Token": _AUTH_TOKEN})
            ).status_code == 404


@pytest.mark.parametrize("resource_path", _MEDIA_RESOURCE_PATHS)
async def test_media_resource_ticket_enforcement_for_all_six_endpoints(
    monkeypatch: pytest.MonkeyPatch,
    resource_path: str,
) -> None:
    _configure_nonprod(monkeypatch)
    app = create_app()
    _override_unit_account_context(app)
    now = int(time.time())
    other_path = _MEDIA_RESOURCE_PATHS[
        (_MEDIA_RESOURCE_PATHS.index(resource_path) + 1) % len(_MEDIA_RESOURCE_PATHS)
    ]

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # 1. Missing ticket -> 401
        r_missing = await client.get(resource_path)
        assert r_missing.status_code == 401

        # 2. Expired ticket -> 401 RESOURCE_TICKET_EXPIRED
        expired = _forge_ticket(resource_path, access_token=_AUTH_TOKEN, exp=now - 10)
        r_exp = await client.get(
            resource_path,
            headers={"Cookie": f"{_cookie_name(resource_path)}={expired}"},
        )
        assert r_exp.status_code == 401
        assert r_exp.json()["code"] == "RESOURCE_TICKET_EXPIRED"

        # 3. Tampered ticket -> 401 RESOURCE_TICKET_INVALID
        tampered = expired[:-2] + ("00" if not expired.endswith("00") else "11")
        r_bad = await client.get(
            resource_path,
            headers={"Cookie": f"{_cookie_name(resource_path)}={tampered}"},
        )
        assert r_bad.status_code == 401
        assert r_bad.json()["code"] == "RESOURCE_TICKET_INVALID"

        # 4. Cross-resource ticket sent under its original cookie name -> 403
        other_ticket = _forge_ticket(other_path, access_token=_AUTH_TOKEN, exp=now + 120)
        r_cross_orig = await client.get(
            resource_path,
            headers={"Cookie": f"{_cookie_name(other_path)}={other_ticket}"},
        )
        assert r_cross_orig.status_code == 403
        assert r_cross_orig.json()["code"] == "RESOURCE_TICKET_SCOPE_MISMATCH"

        # 5. Cross-resource ticket renamed to target cookie name -> 403
        r_cross_renamed = await client.get(
            resource_path,
            headers={"Cookie": f"{_cookie_name(resource_path)}={other_ticket}"},
        )
        assert r_cross_renamed.status_code == 403
        assert r_cross_renamed.json()["code"] == "RESOURCE_TICKET_SCOPE_MISMATCH"

        # 6. Valid ticket via endpoint passes auth guard (reaches route, not 401/403)
        mint = await client.post(
            "/api/v1/auth/resource-tickets",
            headers={"X-Access-Token": _AUTH_TOKEN},
            json={"resource_path": resource_path},
        )
        assert mint.status_code == 200
        set_cookie = mint.headers.get("set-cookie", "").lower()
        assert "httponly" in set_cookie
        assert "samesite=strict" in set_cookie
        assert "path=/" in set_cookie

        cookie_val = mint.cookies.get(_cookie_name(resource_path))
        assert cookie_val
        r_valid = await client.get(
            resource_path,
            headers={"Cookie": f"{_cookie_name(resource_path)}={cookie_val}"},
        )
        assert r_valid.status_code not in {401, 403}

        # 7. Resource ticket cannot access regular business endpoints -> 401
        r_biz = await client.get(
            "/api/v1/products",
            headers={"Cookie": f"{_cookie_name(resource_path)}={cookie_val}"},
        )
        assert r_biz.status_code == 401


@pytest.mark.parametrize(
    "bad_path",
    [
        "/api/v1/products",
        "/api/v1/video-projects/../products",
        f"/api/v1/video-projects/{uuid4()}/artifact?foo=bar",
        "/api/v1/video-projects/motion-references/.hidden.mp4",
        "https://evil.example/api/v1/video-projects/x/artifact",
    ],
)
async def test_resource_ticket_rejects_disallowed_paths(
    monkeypatch: pytest.MonkeyPatch,
    bad_path: str,
) -> None:
    _configure_nonprod(monkeypatch)
    app = create_app()
    _override_unit_account_context(app)
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"X-Access-Token": _AUTH_TOKEN},
    ) as client:
        resp = await client.post(
            "/api/v1/auth/resource-tickets",
            json={"resource_path": bad_path},
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == "RESOURCE_TICKET_PATH_NOT_ALLOWED"


def test_auth_module_exists() -> None:
    assert importlib.import_module("app.api.auth") is not None


@pytest.mark.parametrize("method", ["GET", "POST"])
async def test_reconciliation_routes_require_access_token(
    monkeypatch: pytest.MonkeyPatch,
    method: str,
) -> None:
    _configure_nonprod(monkeypatch)
    app = create_app()
    _override_unit_account_context(app)
    target = f"/api/v1/video-projects/{uuid4()}/reconciliations"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        unauth = await client.request(method, target)
        assert unauth.status_code == 401
        assert unauth.headers.get("content-type") == "application/problem+json"

        authed = await client.request(
            method,
            target,
            headers={"X-Access-Token": _AUTH_TOKEN},
            json={} if method == "POST" else None,
        )
        assert authed.status_code not in {401, 403}


@pytest.mark.parametrize(
    ("env_name", "expected_private_allowed", "expected_docs_status"),
    [
        ("development", True, 200),
        ("test", True, 200),
        ("staging", True, 200),
        ("production", False, 404),
    ],
)
async def test_environment_matrix_for_guardrails_docs_and_private_base_urls(
    monkeypatch: pytest.MonkeyPatch,
    env_name: str,
    expected_private_allowed: bool,
    expected_docs_status: int,
) -> None:
    _configure_nonprod(monkeypatch)
    monkeypatch.setattr(settings, "environment", env_name)
    monkeypatch.setattr(settings, "allow_private_provider_base_urls", True)
    monkeypatch.setattr(
        settings,
        "database_url",
        "postgresql+asyncpg://app:strong-prod-secret@db:5432/rem",
    )

    assert settings.private_provider_base_urls_allowed is expected_private_allowed

    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Default-deny active for business endpoints in all 4 environments;
        # OpenAPI docs stay browsable in non-production and return 404 in production.
        assert (await client.get("/api/v1/products")).status_code == 401
        assert (await client.get("/docs")).status_code == (
            404 if env_name == "production" else 200
        )
        docs_authed = await client.get("/docs", headers={"X-Access-Token": _AUTH_TOKEN})
        assert docs_authed.status_code == expected_docs_status


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/v1/product-imports"),
        ("GET", "/api/v1/products"),
        ("PUT", "/api/v1/settings/providers/openai"),
        ("POST", "/api/v1/video-projects"),
        ("POST", "/api/v1/video-projects/motion-references"),
        ("POST", f"/api/v1/video-projects/{uuid4()}/assets"),
        ("GET", f"/api/v1/video-projects/{uuid4()}/review/bundle"),
    ],
)
async def test_m1_2_endpoints_require_access_token_under_m1_1_guard(
    monkeypatch: pytest.MonkeyPatch,
    method: str,
    path: str,
) -> None:
    _configure_nonprod(monkeypatch)
    app = create_app()
    _override_unit_account_context(app)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        unauth = await client.request(method, path)
        assert unauth.status_code == 401
        assert unauth.json()["code"] == "desktop-bearer-required"

        headers = {"X-Access-Token": _AUTH_TOKEN}
        if path.startswith("/api/v1/settings/"):
            headers["X-Settings-Token"] = _WRITE_TOKEN
        authed = await client.request(method, path, headers=headers)
        assert authed.status_code not in {401, 403}


async def test_legacy_v1_and_v2_resource_tickets_are_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_nonprod(monkeypatch)
    app = create_app()
    _override_unit_account_context(app)
    resource_path = _MEDIA_RESOURCE_PATHS[0]
    exp = int(time.time()) + 120
    v1_ticket = _forge_legacy_v1_ticket(
        resource_path,
        access_token=_AUTH_TOKEN,
        exp=exp,
    )
    v2_ticket = _forge_legacy_v2_ticket(
        resource_path,
        access_token=_AUTH_TOKEN,
        exp=exp,
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp_v1 = await client.get(
            resource_path,
            headers={"Cookie": f"{_cookie_name(resource_path)}={v1_ticket}"},
        )
        assert resp_v1.status_code == 401
        assert resp_v1.json()["code"] == "RESOURCE_TICKET_INVALID"

        resp_v2 = await client.get(
            resource_path,
            headers={"Cookie": f"{_cookie_name(resource_path)}={v2_ticket}"},
        )
        assert resp_v2.status_code == 401
        assert resp_v2.json()["code"] == "RESOURCE_TICKET_INVALID"
