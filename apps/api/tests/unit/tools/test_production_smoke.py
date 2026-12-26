from __future__ import annotations

import json
import uuid

import httpx
import production_smoke
import pytest

EXPECTED_SCENES = [
    {"key": key}
    for key in (
        "product_direct",
        "brand_campaign",
        "influencer_remix",
        "live_shoot_to_video",
        "brand_vlog",
        "fast_mode",
    )
]


def _happy_handler(
    *,
    expected_token: str | None,
    recorded_headers: list[dict[str, str]],
    recorded_paths: list[str],
    project_id: str | None = None,
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        recorded_headers.append(dict(request.headers))
        recorded_paths.append(request.url.path)

        if request.url.path == "/health/ready":
            return httpx.Response(200, json={"status": "ok"})

        if expected_token is not None and request.headers.get("x-access-token") != expected_token:
            return httpx.Response(401, json={"detail": "Unauthorized"})

        if request.url.path == "/api/desktop/v1/video-scenes":
            return httpx.Response(200, json=EXPECTED_SCENES)
        if request.url.path == "/api/desktop/v1/settings/providers":
            return httpx.Response(
                200,
                json={"providers": [{"provider_key": "openai", "masked_key": "****abcd"}]},
            )
        if request.url.path == "/api/desktop/v1/billing/summary":
            return httpx.Response(200, json={"source": "tencent_billing"})
        if request.url.path == "/api/desktop/v1/video-projects":
            return httpx.Response(200, json=[])
        if project_id:
            if request.url.path == f"/api/desktop/v1/video-projects/{project_id}":
                return httpx.Response(200, json={"id": project_id})
            if request.url.path == f"/api/desktop/v1/video-projects/{project_id}/budget":
                return httpx.Response(200, json={"limits": {}})
            if request.url.path == f"/api/desktop/v1/video-projects/{project_id}/review":
                return httpx.Response(200, json={"verdict": "pass"})
            if request.url.path == f"/api/desktop/v1/video-projects/{project_id}/receipts":
                return httpx.Response(200, json=[{"payload": {}}])
        return httpx.Response(404, json={"detail": "Not found"})

    return httpx.MockTransport(handler)


def test_sends_access_token_header_on_all_requests_and_never_leaks_secret(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    secret = "super-secret-smoke-token-value-12345"
    project_id = str(uuid.uuid4())
    recorded_headers: list[dict[str, str]] = []
    recorded_paths: list[str] = []
    transport = _happy_handler(
        expected_token=secret,
        recorded_headers=recorded_headers,
        recorded_paths=recorded_paths,
        project_id=project_id,
    )
    monkeypatch.setenv("REM_ACCESS_TOKEN", secret)

    exit_code = production_smoke.main(
        [
            "--base-url",
            "https://smoke.example",
            "--project-id",
            project_id,
            "--month",
            "2026-12",
        ],
        transport=transport,
    )

    captured = capsys.readouterr()
    assert exit_code == 0
    assert len(recorded_paths) == 9
    assert recorded_paths[0] == "/health/ready"
    assert all(path.startswith("/api/desktop/v1/") for path in recorded_paths[1:])
    assert all(headers.get("x-access-token") == secret for headers in recorded_headers)
    assert secret not in captured.out
    assert secret not in captured.err


def test_missing_token_on_401_reports_actionable_hint(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    recorded_headers: list[dict[str, str]] = []
    recorded_paths: list[str] = []
    transport = _happy_handler(
        expected_token="required-token",
        recorded_headers=recorded_headers,
        recorded_paths=recorded_paths,
    )
    monkeypatch.delenv("REM_ACCESS_TOKEN", raising=False)

    exit_code = production_smoke.main(
        ["--base-url", "https://smoke.example", "--month", "2026-12"],
        transport=transport,
    )

    captured = capsys.readouterr()
    assert exit_code == 1
    assert all("x-access-token" not in headers for headers in recorded_headers)
    lines = [json.loads(line) for line in captured.out.strip().splitlines()]
    unauthorized = [line for line in lines[:-1] if not line["ok"]]
    assert len(unauthorized) == 4
    for item in unauthorized:
        detail = str(item["detail"])
        assert "401" in detail
        assert "REM_ACCESS_TOKEN" in detail
    assert "REM_ACCESS_TOKEN" in captured.err
    assert "REM_BEARER_TOKEN" in captured.err


def _root_mode_handler(
    *,
    legacy_toolbox_status: int = 410,
    metrics_status: int = 404,
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/":
            return httpx.Response(
                200, text='<script type="module" src="/assets/index-abc.js"></script>'
            )
        if path == "/console/":
            return httpx.Response(301, headers={"location": "https://smoke.example/"})
        if path == "/console/video-projects":
            return httpx.Response(
                301, headers={"location": "https://smoke.example/video-projects"}
            )
        if path in {"/console/health/ready", "/health/ready"}:
            return httpx.Response(200, json={"status": "ok"})
        if path == "/works":
            return httpx.Response(301, headers={"location": "/video-projects"})
        if path == "/library":
            return httpx.Response(301, headers={"location": "/assets"})
        if path == "/toolbox":
            return httpx.Response(legacy_toolbox_status)
        if path == "/admin/dashboard":
            return httpx.Response(410)
        if path == "/metrics":
            return httpx.Response(metrics_status)
        if path == "/api/desktop/v1/video-scenes":
            return httpx.Response(200, json=EXPECTED_SCENES)
        if path == "/api/desktop/v1/settings/providers":
            return httpx.Response(200, json={"providers": []})
        if path == "/api/desktop/v1/billing/summary":
            return httpx.Response(200, json={"source": "tencent_billing"})
        if path == "/api/desktop/v1/video-projects":
            return httpx.Response(200, json=[])
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def test_root_mode_passes_when_redirects_and_legacy_routes_are_explicit(
    capsys: pytest.CaptureFixture[str],
) -> None:
    exit_code = production_smoke.main(
        ["--base-url", "https://smoke.example", "--mode", "root", "--month", "2026-12"],
        transport=_root_mode_handler(),
    )
    captured = capsys.readouterr()
    assert exit_code == 0, captured.out
    summary = json.loads(captured.out.strip().splitlines()[-1])
    assert summary == {"checks": 11, "failed": 0}


def test_root_mode_fails_on_silent_404_or_exposed_metrics(
    capsys: pytest.CaptureFixture[str],
) -> None:
    exit_code = production_smoke.main(
        ["--base-url", "https://smoke.example", "--mode", "root", "--month", "2026-12"],
        transport=_root_mode_handler(legacy_toolbox_status=404, metrics_status=200),
    )
    captured = capsys.readouterr()
    assert exit_code == 1
    lines = [json.loads(line) for line in captured.out.strip().splitlines()[:-1]]
    failed_names = {item["check"] for item in lines if not item["ok"]}
    assert "legacy_paths_no_silent_404" in failed_names
    assert "metrics_hidden" in failed_names


def test_sends_bearer_token_and_billing_account_header_when_configured(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    bearer = "eyJhbGciOiJSUzI1NiJ9.synthetic.bearer"
    billing_id = str(uuid.uuid4())
    recorded_headers: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        recorded_headers.append(dict(request.headers))
        if request.url.path == "/health/ready":
            return httpx.Response(200, json={"status": "ok"})
        if request.headers.get("authorization") != f"Bearer {bearer}":
            return httpx.Response(401, json={"code": "desktop-bearer-required"})
        if request.headers.get("x-billing-account") != billing_id:
            return httpx.Response(400, json={"code": "ACCOUNT_CONTEXT_REQUIRED"})
        if request.url.path == "/api/desktop/v1/video-scenes":
            return httpx.Response(200, json=EXPECTED_SCENES)
        if request.url.path == "/api/desktop/v1/settings/providers":
            return httpx.Response(
                200,
                json={"providers": [{"provider_key": "openai", "masked_key": "****abcd"}]},
            )
        if request.url.path == "/api/desktop/v1/billing/summary":
            return httpx.Response(200, json={"source": "tencent_billing"})
        if request.url.path == "/api/desktop/v1/video-projects":
            return httpx.Response(200, json=[])
        return httpx.Response(404)

    monkeypatch.setenv("REM_BEARER_TOKEN", bearer)
    monkeypatch.setenv("REM_BILLING_ACCOUNT_ID", billing_id)
    monkeypatch.delenv("REM_ACCESS_TOKEN", raising=False)

    code = production_smoke.main(
        ["--base-url", "https://smoke.example", "--month", "2026-12"],
        transport=httpx.MockTransport(handler),
    )
    captured = capsys.readouterr()
    assert code == 0
    assert all(h.get("authorization") == f"Bearer {bearer}" for h in recorded_headers)
    assert all(h.get("x-billing-account") == billing_id for h in recorded_headers)
    assert bearer not in captured.out
    assert bearer not in captured.err


def test_custom_access_token_env_reads_token_and_names_var_when_missing(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    secret = "custom-env-smoke-secret-67890"
    recorded_headers: list[dict[str, str]] = []
    recorded_paths: list[str] = []
    transport = _happy_handler(
        expected_token=secret,
        recorded_headers=recorded_headers,
        recorded_paths=recorded_paths,
    )
    monkeypatch.delenv("REM_ACCESS_TOKEN", raising=False)
    monkeypatch.setenv("CUSTOM_SMOKE_TOKEN", secret)

    exit_code = production_smoke.main(
        [
            "--base-url",
            "https://smoke.example",
            "--month",
            "2026-12",
            "--access-token-env",
            "CUSTOM_SMOKE_TOKEN",
        ],
        transport=transport,
    )
    captured = capsys.readouterr()
    assert exit_code == 0
    assert all(headers.get("x-access-token") == secret for headers in recorded_headers)
    assert secret not in captured.out
    assert secret not in captured.err

    monkeypatch.delenv("CUSTOM_SMOKE_TOKEN", raising=False)
    missing_code = production_smoke.main(
        [
            "--base-url",
            "https://smoke.example",
            "--month",
            "2026-12",
            "--access-token-env",
            "CUSTOM_SMOKE_TOKEN",
        ],
        transport=transport,
    )
    missing_captured = capsys.readouterr()
    assert missing_code == 1
    assert "CUSTOM_SMOKE_TOKEN" in missing_captured.out
    assert "CUSTOM_SMOKE_TOKEN" in missing_captured.err


def test_rejected_token_does_not_leak_plaintext(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    wrong_secret = "wrong-secret-token-never-print-me"
    recorded_headers: list[dict[str, str]] = []
    recorded_paths: list[str] = []
    transport = _happy_handler(
        expected_token="different-expected-token",
        recorded_headers=recorded_headers,
        recorded_paths=recorded_paths,
    )
    monkeypatch.setenv("REM_ACCESS_TOKEN", wrong_secret)

    exit_code = production_smoke.main(
        ["--base-url", "https://smoke.example", "--month", "2026-12"],
        transport=transport,
    )

    captured = capsys.readouterr()
    assert exit_code == 1
    assert wrong_secret not in captured.out
    assert wrong_secret not in captured.err
    assert "REM_ACCESS_TOKEN" in captured.out


def test_transport_error_redacts_secret_token(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    secret = "leak-probe-secret-token-99999"

    def failing_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(
            f"failed request with header {request.headers.get('x-access-token')}",
            request=request,
        )

    monkeypatch.setenv("REM_ACCESS_TOKEN", secret)
    exit_code = production_smoke.main(
        ["--base-url", "https://smoke.example", "--month", "2026-12"],
        transport=httpx.MockTransport(failing_handler),
    )

    captured = capsys.readouterr()
    assert exit_code == 1
    assert secret not in captured.out
    assert secret not in captured.err
    assert "[REDACTED]" in captured.err

    with pytest.raises(httpx.HTTPError) as exc_info:
        production_smoke.run(
            "https://smoke.example",
            None,
            "2026-12",
            access_token=secret,
            transport=httpx.MockTransport(failing_handler),
        )
    assert secret not in str(exc_info.value)
    assert "[REDACTED]" in str(exc_info.value)


def test_cli_does_not_accept_raw_access_token_flag() -> None:
    with pytest.raises(SystemExit) as exc_info:
        production_smoke.main(
            [
                "--base-url",
                "https://smoke.example",
                "--access-token",
                "should-be-rejected",
            ]
        )
    assert exc_info.value.code == 2
