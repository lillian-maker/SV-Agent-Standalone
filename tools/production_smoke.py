import argparse
import json
import os
import sys
from collections.abc import Mapping
from datetime import UTC, datetime

import httpx

DEFAULT_ACCESS_TOKEN_ENV = "REM_ACCESS_TOKEN"
DEFAULT_BEARER_TOKEN_ENV = "REM_BEARER_TOKEN"
DEFAULT_BILLING_ACCOUNT_ENV = "REM_BILLING_ACCOUNT_ID"
DEFAULT_API_PREFIX = "/api/desktop/v1"
ACCESS_TOKEN_HEADER = "X-Access-Token"
BILLING_ACCOUNT_HEADER = "X-Billing-Account"

EXPECTED_SCENES = {
    "product_direct",
    "brand_campaign",
    "influencer_remix",
    "live_shoot_to_video",
    "brand_vlog",
    "fast_mode",
}


def resolve_access_token(
    env_var: str = DEFAULT_ACCESS_TOKEN_ENV,
    environ: Mapping[str, str] | None = None,
) -> str | None:
    source = os.environ if environ is None else environ
    raw = source.get(env_var, "").strip()
    return raw or None


def _redact_secret(text: str, secret: str) -> str:
    if not secret:
        return text
    return text.replace(secret, "[REDACTED]")


def _status_detail(
    status_code: int,
    *,
    has_token: bool,
    access_token_env: str,
    extra: str | None = None,
) -> str:
    detail = f"HTTP {status_code}"
    if extra:
        detail = f"{detail}, {extra}"
    if status_code == 401:
        if has_token:
            detail = f"{detail} (access token from {access_token_env} was rejected)"
        else:
            detail = (
                f"{detail} (missing access token; set {access_token_env} in the "
                "environment or pass --access-token-env <VAR>)"
            )
    return detail


def _result(name: str, ok: bool, detail: str, *, secret: str = "") -> dict[str, object]:
    return {"check": name, "ok": ok, "detail": _redact_secret(detail, secret)}


def _get(
    client: httpx.Client,
    path: str,
    *,
    secret: str = "",
    follow_redirects: bool = False,
) -> httpx.Response:
    try:
        return client.get(path, timeout=30, follow_redirects=follow_redirects)
    except httpx.HTTPError as exc:
        raise httpx.HTTPError(_redact_secret(str(exc), secret)) from None


def _run_root_mode_checks(
    client: httpx.Client,
    *,
    has_token: bool,
    access_token_env: str,
    token: str,
) -> list[dict[str, object]]:
    results: list[dict[str, object]] = []

    root_resp = _get(client, "/", secret=token, follow_redirects=False)
    root_body = root_resp.text if root_resp.status_code == 200 else ""
    root_ok = (
        root_resp.status_code == 200
        and "/assets/" in root_body
        and "/console/assets/" not in root_body
    )
    results.append(
        _result(
            "root_spa_served",
            root_ok,
            _status_detail(
                root_resp.status_code,
                has_token=has_token,
                access_token_env=access_token_env,
                extra="root_assets" if root_ok else "missing root /assets/ or still /console/",
            ),
            secret=token,
        )
    )

    console_root = _get(client, "/console/", secret=token, follow_redirects=False)
    loc_root = console_root.headers.get("location", "")
    console_root_ok = (
        console_root.status_code == 301
        and loc_root.endswith("/")
        and "/console/" not in loc_root
    )
    results.append(
        _result(
            "console_root_redirect",
            console_root_ok,
            _status_detail(
                console_root.status_code,
                has_token=has_token,
                access_token_env=access_token_env,
                extra=f"location={loc_root}",
            ),
            secret=token,
        )
    )

    console_sub = _get(client, "/console/video-projects", secret=token, follow_redirects=False)
    loc_sub = console_sub.headers.get("location", "")
    console_sub_ok = console_sub.status_code == 301 and loc_sub.endswith("/video-projects")
    results.append(
        _result(
            "console_subpath_redirect",
            console_sub_ok,
            _status_detail(
                console_sub.status_code,
                has_token=has_token,
                access_token_env=access_token_env,
                extra=f"location={loc_sub}",
            ),
            secret=token,
        )
    )

    compat_resp = _get(client, "/console/health/ready", secret=token, follow_redirects=False)
    compat_ok = compat_resp.status_code == 200 and compat_resp.json().get("status") == "ok"
    results.append(
        _result(
            "console_api_compat",
            compat_ok,
            _status_detail(
                compat_resp.status_code,
                has_token=has_token,
                access_token_env=access_token_env,
            ),
            secret=token,
        )
    )

    legacy_statuses: dict[str, int] = {}
    bad_legacy: list[str] = []
    for legacy_path in ("/works", "/library", "/toolbox", "/admin/dashboard"):
        resp = _get(client, legacy_path, secret=token, follow_redirects=False)
        legacy_statuses[legacy_path] = resp.status_code
        if resp.status_code not in {301, 302, 308, 410}:
            bad_legacy.append(f"{legacy_path}={resp.status_code}")
    results.append(
        _result(
            "legacy_paths_no_silent_404",
            len(bad_legacy) == 0,
            ", ".join(f"{k}:{v}" for k, v in legacy_statuses.items()),
            secret=token,
        )
    )

    metrics_resp = _get(client, "/metrics", secret=token, follow_redirects=False)
    results.append(
        _result(
            "metrics_hidden",
            metrics_resp.status_code == 404,
            _status_detail(
                metrics_resp.status_code,
                has_token=has_token,
                access_token_env=access_token_env,
            ),
            secret=token,
        )
    )

    return results


def run(
    base_url: str,
    project_id: str | None,
    month: str,
    *,
    mode: str = "console",
    allow_missing_billing_credential: bool = False,
    access_token: str | None = None,
    access_token_env: str = DEFAULT_ACCESS_TOKEN_ENV,
    bearer_token: str | None = None,
    bearer_token_env: str = DEFAULT_BEARER_TOKEN_ENV,
    billing_account_id: str | None = None,
    api_prefix: str = DEFAULT_API_PREFIX,
    transport: httpx.BaseTransport | None = None,
) -> list[dict[str, object]]:
    prefix = api_prefix.rstrip("/")
    bearer = bearer_token.strip() if bearer_token else ""
    legacy = access_token.strip() if access_token else ""
    billing = billing_account_id.strip() if billing_account_id else ""
    if bearer:
        token = bearer
        access_token_env = bearer_token_env
        headers: dict[str, str] = {"Authorization": f"Bearer {bearer}"}
    elif legacy:
        token = legacy
        headers = {ACCESS_TOKEN_HEADER: legacy}
    else:
        token = ""
        headers = {}
    if billing:
        headers[BILLING_ACCOUNT_HEADER] = billing
    has_token = bool(token)
    results: list[dict[str, object]] = []
    with httpx.Client(
        base_url=base_url.rstrip("/"),
        headers=headers,
        transport=transport,
        trust_env=False,
    ) as client:
        if mode == "root":
            results.extend(
                _run_root_mode_checks(
                    client,
                    has_token=has_token,
                    access_token_env=access_token_env,
                    token=token,
                )
            )
        response = _get(client, "/health/ready", secret=token)
        ready_ok = response.status_code == 200 and response.json().get("status") == "ok"
        results.append(
            _result(
                "health_ready",
                ready_ok,
                _status_detail(
                    response.status_code,
                    has_token=has_token,
                    access_token_env=access_token_env,
                ),
                secret=token,
            )
        )

        response = _get(client, f"{prefix}/video-scenes", secret=token)
        scenes = response.json() if response.status_code == 200 else []
        keys = {scene.get("key") for scene in scenes if isinstance(scene, dict)}
        extra = f"scenes={len(keys)}" if response.status_code == 200 else None
        results.append(
            _result(
                "scene_catalog",
                response.status_code == 200 and EXPECTED_SCENES <= keys,
                _status_detail(
                    response.status_code,
                    has_token=has_token,
                    access_token_env=access_token_env,
                    extra=extra,
                ),
                secret=token,
            )
        )

        response = _get(client, f"{prefix}/settings/providers", secret=token)
        providers = (
            response.json().get("providers", []) if response.status_code == 200 else []
        )
        plaintext = any("api_key" in provider for provider in providers)
        masked_ok = all(
            provider.get("masked_key") is None
            or (
                isinstance(provider.get("masked_key"), str)
                and provider["masked_key"].startswith("****")
                and len(provider["masked_key"]) <= 8
            )
            for provider in providers
        )
        extra = f"providers={len(providers)}" if response.status_code == 200 else None
        results.append(
            _result(
                "provider_secrets_masked",
                response.status_code == 200 and not plaintext and masked_ok,
                _status_detail(
                    response.status_code,
                    has_token=has_token,
                    access_token_env=access_token_env,
                    extra=extra,
                ),
                secret=token,
            )
        )

        response = _get(client, f"{prefix}/billing/summary?month={month}", secret=token)
        if response.status_code == 200:
            body = response.json()
            billing_ok = body.get("source") == "tencent_billing"
            detail = _status_detail(
                response.status_code,
                has_token=has_token,
                access_token_env=access_token_env,
                extra="tencent_billing",
            )
        elif response.status_code == 403:
            body = response.json()
            billing_ok = body.get("code") == "BILLING_PERMISSION_REQUIRED"
            detail = _status_detail(
                response.status_code,
                has_token=has_token,
                access_token_env=access_token_env,
                extra="CAM permission required",
            )
        elif (
            response.status_code == 422
            and allow_missing_billing_credential
            and response.json().get("code") == "TENCENT_BILLING_CREDENTIAL_MISSING"
        ):
            billing_ok = True
            detail = _status_detail(
                response.status_code,
                has_token=has_token,
                access_token_env=access_token_env,
                extra="missing credential (allowed local smoke)",
            )
        else:
            billing_ok = False
            detail = _status_detail(
                response.status_code,
                has_token=has_token,
                access_token_env=access_token_env,
            )
        results.append(_result("billing_gate", billing_ok, detail, secret=token))

        response = _get(client, f"{prefix}/video-projects?limit=1", secret=token)
        results.append(
            _result(
                "video_projects_read",
                response.status_code == 200 and isinstance(response.json(), list),
                _status_detail(
                    response.status_code,
                    has_token=has_token,
                    access_token_env=access_token_env,
                ),
                secret=token,
            )
        )

        if project_id:
            response = _get(
                client, f"{prefix}/video-projects/{project_id}", secret=token
            )
            project_ok = response.status_code == 200
            results.append(
                _result(
                    "project_read",
                    project_ok,
                    _status_detail(
                        response.status_code,
                        has_token=has_token,
                        access_token_env=access_token_env,
                    ),
                    secret=token,
                )
            )
            response = _get(
                client, f"{prefix}/video-projects/{project_id}/budget", secret=token
            )
            budget_ok = response.status_code == 200 and "limits" in response.json()
            results.append(
                _result(
                    "project_budget",
                    budget_ok,
                    _status_detail(
                        response.status_code,
                        has_token=has_token,
                        access_token_env=access_token_env,
                    ),
                    secret=token,
                )
            )
            response = _get(
                client, f"{prefix}/video-projects/{project_id}/review", secret=token
            )
            review_ok = response.status_code == 200 and "verdict" in response.json()
            results.append(
                _result(
                    "project_review",
                    review_ok,
                    _status_detail(
                        response.status_code,
                        has_token=has_token,
                        access_token_env=access_token_env,
                    ),
                    secret=token,
                )
            )
            response = _get(
                client, f"{prefix}/video-projects/{project_id}/receipts", secret=token
            )
            receipts = response.json() if response.status_code == 200 else []
            leaked = any(
                "task_id" in item.get("payload", {})
                for item in receipts
                if isinstance(item, dict)
            )
            extra = f"receipts={len(receipts)}" if response.status_code == 200 else None
            results.append(
                _result(
                    "receipts_redacted",
                    response.status_code == 200 and not leaked,
                    _status_detail(
                        response.status_code,
                        has_token=has_token,
                        access_token_env=access_token_env,
                        extra=extra,
                    ),
                    secret=token,
                )
            )
    return results


def main(
    argv: list[str] | None = None,
    *,
    transport: httpx.BaseTransport | None = None,
) -> int:
    parser = argparse.ArgumentParser(
        description="Read-only production acceptance checks.",
        allow_abbrev=False,
    )
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--project-id", default=None)
    parser.add_argument(
        "--month",
        default=datetime.now(UTC).strftime("%Y-%m"),
    )
    parser.add_argument(
        "--bearer-token-env",
        default=DEFAULT_BEARER_TOKEN_ENV,
        help=(
            "Environment variable holding the OIDC Desktop Bearer JWT "
            f"(default: {DEFAULT_BEARER_TOKEN_ENV})."
        ),
    )
    parser.add_argument(
        "--billing-account-env",
        default=DEFAULT_BILLING_ACCOUNT_ENV,
        help=(
            f"Environment variable holding the {BILLING_ACCOUNT_HEADER} UUID "
            f"(default: {DEFAULT_BILLING_ACCOUNT_ENV})."
        ),
    )
    parser.add_argument(
        "--access-token-env",
        "--legacy-access-token-env",
        dest="access_token_env",
        default=DEFAULT_ACCESS_TOKEN_ENV,
        help=(
            f"Break-glass environment variable holding the {ACCESS_TOKEN_HEADER} value "
            f"(default: {DEFAULT_ACCESS_TOKEN_ENV})."
        ),
    )
    parser.add_argument(
        "--api-prefix",
        default=DEFAULT_API_PREFIX,
        help=f"API route prefix for business checks (default: {DEFAULT_API_PREFIX}).",
    )
    parser.add_argument(
        "--mode",
        choices=("console", "root"),
        default="console",
        help="Check mode: 'console' (legacy /console/ prefix) or 'root' (post-cutover / routing).",
    )
    parser.add_argument(
        "--allow-missing-billing-credential",
        action="store_true",
        help="Accept TENCENT_BILLING_CREDENTIAL_MISSING for a local production-like smoke.",
    )
    args = parser.parse_args(argv)
    bearer_token = resolve_access_token(args.bearer_token_env)
    billing_account_id = resolve_access_token(args.billing_account_env)
    token = None if bearer_token else resolve_access_token(args.access_token_env)
    effective_secret = bearer_token or token or ""
    try:
        results = run(
            args.base_url,
            args.project_id,
            args.month,
            mode=args.mode,
            allow_missing_billing_credential=args.allow_missing_billing_credential,
            access_token=token,
            access_token_env=args.access_token_env,
            bearer_token=bearer_token,
            bearer_token_env=args.bearer_token_env,
            billing_account_id=billing_account_id,
            api_prefix=args.api_prefix,
            transport=transport,
        )
    except httpx.HTTPError as exc:
        print(
            f"Smoke request failed: {_redact_secret(str(exc), effective_secret)}",
            file=sys.stderr,
        )
        return 1

    for result in results:
        print(json.dumps(result, ensure_ascii=False))
    failed = [result for result in results if not result["ok"]]
    missing_token_401 = not effective_secret and any(
        not result["ok"] and str(result["detail"]).startswith("HTTP 401")
        for result in failed
    )
    if missing_token_401:
        print(
            f"Hint: received HTTP 401 without Bearer or {ACCESS_TOKEN_HEADER}. "
            f"Export {args.bearer_token_env} and {args.billing_account_env} "
            f"(or break-glass {args.access_token_env}) before running this command.",
            file=sys.stderr,
        )
    print(
        json.dumps(
            {"checks": len(results), "failed": len(failed)},
            ensure_ascii=False,
        )
    )
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
