from __future__ import annotations

import json
import re
import unittest
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]

from tools.ci.pip_audit_ignores import DEFAULT_IGNORES_PATH, load_and_validate_ignores

REPO_ROOT = Path(__file__).parents[3]
CI_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"
PLAYWRIGHT_CONFIG = REPO_ROOT / "apps" / "web" / "playwright.config.ts"
ALLOWED_SKIPS = REPO_ROOT / "tools" / "ci" / "allowed_skips.json"
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
FERNET_LITERAL_RE = re.compile(r"[A-Za-z0-9_-]{43}=")


def _load_workflow() -> dict[str, Any]:
    data = yaml.safe_load(CI_WORKFLOW.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _collect_uses(node: Any) -> list[str]:
    found: list[str] = []
    if isinstance(node, dict):
        uses = node.get("uses")
        if isinstance(uses, str):
            found.append(uses)
        for value in node.values():
            found.extend(_collect_uses(value))
    elif isinstance(node, list):
        for item in node:
            found.extend(_collect_uses(item))
    return found


class CiWorkflowHygieneTests(unittest.TestCase):
    def test_no_literal_fernet_key_in_ci_workflow(self) -> None:
        raw = CI_WORKFLOW.read_text(encoding="utf-8")
        workflow = _load_workflow()

        for job_name, job in workflow.get("jobs", {}).items():
            env = job.get("env") or {}
            self.assertNotIn(
                "REM_CREDENTIAL_ENCRYPTION_KEY",
                env,
                f"job {job_name!r} defines static REM_CREDENTIAL_ENCRYPTION_KEY in env:",
            )
            for step in job.get("steps", []):
                step_env = step.get("env") or {}
                if step.get("name") in {
                    "Start hardened production compose E2E stack",
                    "Compose logs on failure",
                }:
                    self.assertEqual(
                        step_env.get("REM_CREDENTIAL_ENCRYPTION_KEY"),
                        "${{ env.REM_CREDENTIAL_ENCRYPTION_KEY }}",
                    )
                    continue
                self.assertNotIn(
                    "REM_CREDENTIAL_ENCRYPTION_KEY",
                    step_env,
                    f"step {step.get('name')!r} defines static REM_CREDENTIAL_ENCRYPTION_KEY",
                )

        matches = FERNET_LITERAL_RE.findall(raw)
        self.assertEqual(
            matches, [], f"Found Fernet-like literal(s) in ci.yml: {len(matches)}"
        )

    def test_generates_masked_ephemeral_fernet_key_at_runtime(self) -> None:
        workflow = _load_workflow()
        for job_name in ("pr-quick", "main-full"):
            steps = workflow["jobs"][job_name]["steps"]
            matching = [
                step
                for step in steps
                if isinstance(step.get("run"), str)
                and "Fernet.generate_key()" in step["run"]
                and "REM_CREDENTIAL_ENCRYPTION_KEY" in step["run"]
            ]
            self.assertEqual(
                len(matching),
                1,
                f"Expected one runtime Fernet key generation step in {job_name}",
            )
            script = matching[0]["run"]
            self.assertIn("::add-mask::", script)
            self.assertIn("GITHUB_ENV", script)

    def test_actions_pinned_to_commit_sha(self) -> None:
        uses_refs = _collect_uses(_load_workflow())
        self.assertGreater(len(uses_refs), 0)
        for ref in uses_refs:
            with self.subTest(ref=ref):
                self.assertIn("@", ref)
                _, version = ref.rsplit("@", 1)
                self.assertRegex(
                    version, SHA_RE, f"Action {ref!r} is not pinned to a 40-hex SHA"
                )

    def test_minimal_permissions_and_no_repo_secrets(self) -> None:
        raw = CI_WORKFLOW.read_text(encoding="utf-8")
        workflow = _load_workflow()
        self.assertEqual(workflow.get("permissions"), {"contents": "read"})
        self.assertNotIn("secrets.", raw)

    def test_split_gates_and_workflow_dispatch(self) -> None:
        raw = CI_WORKFLOW.read_text(encoding="utf-8")
        workflow = _load_workflow()
        # PyYAML parses bare `on:` as boolean True.
        workflow_raw: dict[Any, Any] = workflow
        triggers = workflow_raw.get("on") or workflow_raw.get(True) or {}
        self.assertIn("workflow_dispatch", triggers)
        self.assertIn("pr-quick", workflow["jobs"])
        self.assertIn("main-full", workflow["jobs"])
        self.assertIn("tools.ci.ffmpeg_media_manifest", raw)
        self.assertIn("docker-compose.prod.yml config", raw)
        self.assertIn("docker-compose.e2e-overlay.yml", raw)
        self.assertIn("tools.ci.check_acceptance_ledger", raw)
        self.assertIn("check:bundle", raw)
        self.assertIn("typecheck:app", raw)
        self.assertIn("typecheck:test", raw)
        self.assertIn("audit --audit-level=high", raw)
        self.assertIn("test_single_head_reversibility_compose_path_and_zero_drift", raw)

    def test_playwright_config_enables_forbid_only_and_json_report(self) -> None:
        text = PLAYWRIGHT_CONFIG.read_text(encoding="utf-8")
        self.assertIn("forbidOnly: true", text)
        self.assertIn("test-results/e2e-report.json", text)
        self.assertIn("retries: 0", text)

    def test_allowed_skips_schema_is_valid_with_reasons(self) -> None:
        data = json.loads(ALLOWED_SKIPS.read_text(encoding="utf-8"))
        self.assertEqual(data.get("schema_version"), 1)
        suites = data.get("suites")
        self.assertIsInstance(suites, dict)
        for suite_name in (
            "backend",
            "frontend",
            "e2e",
            "contracts-backend",
            "contracts-frontend",
            "contracts-infra",
            "load-tools",
        ):
            entries = suites.get(suite_name)
            self.assertIsInstance(entries, list)
            for entry in entries:
                self.assertIsInstance(entry.get("id"), str)
                self.assertTrue(entry["id"].strip())
                self.assertIsInstance(entry.get("reason"), str)
                self.assertTrue(entry["reason"].strip())
        for contract_suite in (
            "contracts-backend",
            "contracts-frontend",
            "contracts-infra",
            "load-tools",
        ):
            self.assertEqual(suites.get(contract_suite), [])

    def test_ci_enforces_pinned_soul_contracts_without_worktree(self) -> None:
        raw = CI_WORKFLOW.read_text(encoding="utf-8")
        workflow = _load_workflow()
        for job_name in ("pr-quick", "main-full"):
            steps = workflow["jobs"][job_name]["steps"]
            soul_checkouts = [
                step
                for step in steps
                if isinstance(step.get("with"), dict)
                and step["with"].get("repository") == "zjgulai/Sage-Native-soul"
            ]
            self.assertEqual(len(soul_checkouts), 1)
            self.assertEqual(soul_checkouts[0]["with"].get("fetch-depth"), 1)
            self.assertEqual(
                soul_checkouts[0]["with"].get("persist-credentials"), False
            )

        self.assertIn("SAGE_REQUIRE_CONTRACTS=1", raw)
        self.assertIn("verify-pin.mjs", raw)
        self.assertNotIn("--worktree", raw)
        self.assertIn("apps/api/tests/contracts", raw)
        self.assertIn("src/contracts", raw)
        self.assertIn("infra/tests", raw)
        self.assertIn("tools.ci.emit_gate_result", raw)
        self.assertIn("generate-evidence-bundle.mjs", raw)

    def test_ci_enforces_openapi_typescript_drift_check(self) -> None:
        raw = CI_WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("tools.ci.generate_openapi_types --check", raw)

    def test_ci_enforces_doc_consistency_repo_slimming_and_pip_audit_fix(self) -> None:
        workflow = _load_workflow()
        pr_quick_runs = "\n".join(
            step.get("run", "")
            for step in workflow["jobs"]["pr-quick"]["steps"]
            if isinstance(step.get("run"), str)
        )
        main_full_steps = workflow["jobs"]["main-full"]["steps"]
        main_full_runs = "\n".join(
            step.get("run", "")
            for step in main_full_steps
            if isinstance(step.get("run"), str)
        )

        self.assertIn("python -m tools.ci.check_doc_consistency", pr_quick_runs)
        self.assertNotIn("--exclude-path", pr_quick_runs)
        self.assertIn("tools/repo_slimming/tests", pr_quick_runs)
        self.assertIn(
            "python -m tools.ci.check_doc_consistency --check-ua", main_full_runs
        )
        self.assertNotIn("--strict-head", main_full_runs)
        self.assertIn("tools/repo_slimming/tests", main_full_runs)

        pr_quick_steps = workflow["jobs"]["pr-quick"]["steps"]
        self.assertEqual(
            [
                step
                for step in pr_quick_steps
                if "pip-audit" in str(step.get("name", ""))
            ],
            [],
        )
        self.assertNotIn("pip-audit", pr_quick_runs)

        pip_audit_steps = [
            step for step in main_full_steps if "pip-audit" in str(step.get("name", ""))
        ]
        self.assertEqual(len(pip_audit_steps), 1)
        self.assertFalse(bool(pip_audit_steps[0].get("continue-on-error")))
        pip_audit_run = pip_audit_steps[0].get("run", "")
        self.assertIn("--no-emit-project", pip_audit_run)
        self.assertIn("tools.ci.pip_audit_ignores", pip_audit_run)
        self.assertNotIn("--ignore-vuln", pip_audit_run)
        self.assertIn('exit "$audit_rc"', pip_audit_run)

    def test_ci_enforces_load_tools_tests_and_gate_result_accounting(self) -> None:
        workflow = _load_workflow()
        for job_name in ("pr-quick", "main-full"):
            runs = "\n".join(
                step.get("run", "")
                for step in workflow["jobs"][job_name]["steps"]
                if isinstance(step.get("run"), str)
            )
            with self.subTest(job=job_name):
                self.assertIn(
                    "python -m pytest tools/load/tests",
                    runs,
                )
                self.assertIn(
                    "--junitxml=test-results/load-tools-junit.xml",
                    runs,
                )
                self.assertIn("--suite load-tools", runs)
                self.assertIn("--report test-results/load-tools-junit.xml", runs)
                self.assertIn("load-tools=test-results/load-tools-junit.xml", runs)

    def test_pip_audit_ignores_file_is_valid_and_empty(self) -> None:
        self.assertEqual(load_and_validate_ignores(DEFAULT_IGNORES_PATH), [])


if __name__ == "__main__":
    unittest.main()
