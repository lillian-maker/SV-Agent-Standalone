import argparse
import json
from datetime import UTC, datetime

import httpx

EXPECTED_SCENES = {
    "product_direct",
    "brand_campaign",
    "influencer_remix",
    "live_shoot_to_video",
    "brand_vlog",
    "fast_mode",
}


def _result(name: str, ok: bool, detail: str) -> dict[str, object]:
    return {"check": name, "ok": ok, "detail": detail}


def _get(client: httpx.Client, path: str) -> httpx.Response:
    return client.get(path, timeout=30)


def run(
    base_url: str,
    project_id: str | None,
    month: str,
    *,
    allow_missing_billing_credential: bool = False,
) -> list[dict[str, object]]:
    results: list[dict[str, object]] = []
    with httpx.Client(base_url=base_url.rstrip("/"), trust_env=False) as client:
        response = _get(client, "/health/ready")
        results.append(
            _result(
                "health_ready",
                response.status_code == 200 and response.json().get("status") == "ok",
                f"HTTP {response.status_code}",
            )
        )

        response = _get(client, "/api/v1/video-scenes")
        scenes = response.json() if response.status_code == 200 else []
        keys = {scene.get("key") for scene in scenes if isinstance(scene, dict)}
        results.append(
            _result(
                "scene_catalog",
                response.status_code == 200 and EXPECTED_SCENES <= keys,
                f"HTTP {response.status_code}, scenes={len(keys)}",
            )
        )

        response = _get(client, "/api/v1/settings/providers")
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
        results.append(
            _result(
                "provider_secrets_masked",
                response.status_code == 200 and not plaintext and masked_ok,
                f"HTTP {response.status_code}, providers={len(providers)}",
            )
        )

        response = _get(client, f"/api/v1/billing/summary?month={month}")
        if response.status_code == 200:
            body = response.json()
            billing_ok = body.get("source") == "tencent_billing"
            detail = "HTTP 200, tencent_billing"
        elif response.status_code == 403:
            body = response.json()
            billing_ok = body.get("code") == "BILLING_PERMISSION_REQUIRED"
            detail = "HTTP 403, CAM permission required"
        elif (
            response.status_code == 422
            and allow_missing_billing_credential
            and response.json().get("code") == "TENCENT_BILLING_CREDENTIAL_MISSING"
        ):
            billing_ok = True
            detail = "HTTP 422, missing credential (allowed local smoke)"
        else:
            billing_ok = False
            detail = f"HTTP {response.status_code}"
        results.append(_result("billing_gate", billing_ok, detail))

        response = _get(client, "/api/v1/video-projects?limit=1")
        results.append(
            _result(
                "video_projects_read",
                response.status_code == 200 and isinstance(response.json(), list),
                f"HTTP {response.status_code}",
            )
        )

        if project_id:
            response = _get(client, f"/api/v1/video-projects/{project_id}")
            project_ok = response.status_code == 200
            results.append(
                _result(
                    "project_read",
                    project_ok,
                    f"HTTP {response.status_code}",
                )
            )
            response = _get(client, f"/api/v1/video-projects/{project_id}/budget")
            budget_ok = response.status_code == 200 and "limits" in response.json()
            results.append(
                _result(
                    "project_budget",
                    budget_ok,
                    f"HTTP {response.status_code}",
                )
            )
            response = _get(client, f"/api/v1/video-projects/{project_id}/review")
            review_ok = response.status_code == 200 and "verdict" in response.json()
            results.append(
                _result(
                    "project_review",
                    review_ok,
                    f"HTTP {response.status_code}",
                )
            )
            response = _get(client, f"/api/v1/video-projects/{project_id}/receipts")
            receipts = response.json() if response.status_code == 200 else []
            leaked = any(
                "task_id" in item.get("payload", {})
                for item in receipts
                if isinstance(item, dict)
            )
            results.append(
                _result(
                    "receipts_redacted",
                    response.status_code == 200 and not leaked,
                    f"HTTP {response.status_code}, receipts={len(receipts)}",
                )
            )
    return results


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Read-only production acceptance checks."
    )
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--project-id", default=None)
    parser.add_argument(
        "--month",
        default=datetime.now(UTC).strftime("%Y-%m"),
    )
    parser.add_argument(
        "--allow-missing-billing-credential",
        action="store_true",
        help="Accept TENCENT_BILLING_CREDENTIAL_MISSING for a local production-like smoke.",
    )
    args = parser.parse_args()
    results = run(
        args.base_url,
        args.project_id,
        args.month,
        allow_missing_billing_credential=args.allow_missing_billing_credential,
    )
    for result in results:
        print(json.dumps(result, ensure_ascii=False))
    failed = [result for result in results if not result["ok"]]
    print(
        json.dumps(
            {"checks": len(results), "failed": len(failed)},
            ensure_ascii=False,
        )
    )
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
