"""W1-FIX test for DEF-W1-004: /api/v1/auth/login and /callback OpenAPI 302 alignment."""

from __future__ import annotations

from pathlib import Path

import yaml

from app.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[5]
CONTRACT_PATH = REPO_ROOT / "docs" / "product" / "studio" / "api-contract.openapi.yaml"


def test_auth_login_and_callback_openapi_declare_302_with_location() -> None:
    runtime_paths = create_app().openapi()["paths"]
    draft_paths = yaml.safe_load(CONTRACT_PATH.read_text(encoding="utf-8"))["paths"]

    for route_path in ("/api/v1/auth/login", "/api/v1/auth/callback"):
        runtime_responses = runtime_paths[route_path]["get"]["responses"]
        draft_responses = draft_paths[route_path]["get"]["responses"]

        assert "200" not in runtime_responses, f"{route_path} runtime must not declare 200"
        assert not any(code.startswith("2") for code in runtime_responses)
        assert "302" in runtime_responses
        assert "Location" in (runtime_responses["302"].get("headers") or {})

        assert not any(code.startswith("2") for code in draft_responses)
        assert "302" in draft_responses
        assert "Location" in (draft_responses["302"].get("headers") or {})
