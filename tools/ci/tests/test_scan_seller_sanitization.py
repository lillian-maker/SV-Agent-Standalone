from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from tools.ci.scan_seller_sanitization import CONTRACT_REL_PATH, main, run_scan


def _make_fake_soul_root(base: Path) -> Path:
    soul_root = base / "soul"
    contract_path = soul_root / CONTRACT_REL_PATH
    contract_path.parent.mkdir(parents=True, exist_ok=True)
    contract_path.write_text(
        json.dumps(
            {
                "rules": [
                    {
                        "rule_id": "RULE-LEGACY-AGENT-BRAND",
                        "category": "legacy",
                        "severity": "hard_block",
                        "pattern": r"\b(?:SV-Agent|AD\s+Agent|AD-Growth)\b",
                        "flags": "",
                    },
                    {
                        "rule_id": "RULE-STORE-ROUTE-CODE",
                        "category": "internal",
                        "severity": "hard_block",
                        "pattern": r"\bST-0[1-6]\b",
                        "flags": "",
                    },
                    {
                        "rule_id": "RULE-INTERNAL-PROTOCOL-JARGON",
                        "category": "jargon",
                        "severity": "ui_warning",
                        "pattern": r"\b(?:MCP|JSON-RPC|Cordis)\b",
                        "flags": "",
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    return soul_root


class ScanSellerSanitizationTests(unittest.TestCase):
    def test_clean_dist_and_nginx_dns_alias_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            soul_root = _make_fake_soul_root(root)
            dist = root / "dist"
            dist.mkdir()
            (dist / "index.html").write_text(
                "<title>Product Video Workbench</title>", encoding="utf-8"
            )
            nginx = root / "nginx.conf"
            nginx.write_text(
                "upstream api { server sv-agent-api:8000; }\n", encoding="utf-8"
            )
            report = run_scan(
                soul_root=soul_root,
                web_dist=dist,
                include_backend_surfaces=False,
                nginx_configs=(nginx,),
            )
            self.assertEqual(report.hard_blocks, ())
            self.assertEqual(report.ui_warnings, ())

    def test_negative_injection_fails_cli_with_exit_1(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            soul_root = _make_fake_soul_root(root)
            dist = root / "dist"
            dist.mkdir()
            (dist / "app.js").write_text(
                'const banner = "SV-Agent FactFrame Momcozy ST-03";',
                encoding="utf-8",
            )
            json_out = root / "report.json"
            exit_code = main(
                [
                    "--soul-root",
                    str(soul_root),
                    "--web-dist",
                    str(dist),
                    "--skip-backend",
                    "--json-out",
                    str(json_out),
                ]
            )
            self.assertEqual(exit_code, 1)
            payload = json.loads(json_out.read_text(encoding="utf-8"))
            found_ids = {item["rule_id"] for item in payload["hard_blocks"]}
            self.assertIn("RULE-LEGACY-AGENT-BRAND", found_ids)
            self.assertIn("RULE-STORE-ROUTE-CODE", found_ids)
            self.assertIn("EXTRA-FACTFRAME", found_ids)
            self.assertIn("EXTRA-MOMCOZY", found_ids)

    def test_ui_warning_does_not_fail_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            soul_root = _make_fake_soul_root(root)
            dist = root / "dist"
            dist.mkdir()
            (dist / "index.html").write_text("<p>Uses MCP helper</p>", encoding="utf-8")
            exit_code = main(
                [
                    "--soul-root",
                    str(soul_root),
                    "--web-dist",
                    str(dist),
                    "--skip-backend",
                ]
            )
            self.assertEqual(exit_code, 0)

    def test_missing_or_empty_web_dist_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            soul_root = _make_fake_soul_root(root)
            missing = root / "does-not-exist"
            self.assertEqual(
                main(
                    [
                        "--soul-root",
                        str(soul_root),
                        "--web-dist",
                        str(missing),
                        "--skip-backend",
                    ]
                ),
                2,
            )
            empty = root / "empty"
            empty.mkdir()
            self.assertEqual(
                main(
                    [
                        "--soul-root",
                        str(soul_root),
                        "--web-dist",
                        str(empty),
                        "--skip-backend",
                    ]
                ),
                2,
            )

    def test_real_soul_contract_loads_when_env_set(self) -> None:
        soul_env = os.environ.get("SOUL_CONTRACTS_ROOT")
        if not soul_env:
            return
        with tempfile.TemporaryDirectory() as tmp:
            dist = Path(tmp) / "dist"
            dist.mkdir()
            (dist / "index.html").write_text(
                "<title>Product Video Workbench</title>", encoding="utf-8"
            )
            report = run_scan(
                soul_root=Path(soul_env),
                web_dist=dist,
                include_backend_surfaces=False,
                nginx_configs=(),
            )
            self.assertEqual(report.soul_rule_count, 24)
            self.assertEqual(report.hard_blocks, ())


if __name__ == "__main__":
    unittest.main()
