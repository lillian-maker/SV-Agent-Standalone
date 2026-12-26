from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools.ci import check_doc_consistency as checker


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def _init_synthetic_repo(root: Path) -> str:
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.name", "Test Bot")
    _git(root, "config", "user.email", "test@example.invalid")
    (root / "README.md").write_text(
        "# Demo\n\nSee [Guide](docs/guide.md).\n", encoding="utf-8"
    )
    (root / "docs" / "operations").mkdir(parents=True)
    (root / "docs" / "guide.md").write_text("# Guide\n", encoding="utf-8")
    (root / "docs" / "operations" / "runbook.md").write_text(
        "# Runbook\n\nDomain: `<PUBLIC_DOMAIN>`.\nLoopback: `127.0.0.1`.\n",
        encoding="utf-8",
    )
    safe_proj = root / "apps" / "api" / "app" / "domain" / "common"
    safe_proj.mkdir(parents=True)
    (safe_proj / "safe_projection.py").write_text("# ok\n", encoding="utf-8")
    tokens = root / "apps" / "web" / "src" / "styles"
    tokens.mkdir(parents=True)
    (tokens / "platform-tokens.css").write_text(":root {}\n", encoding="utf-8")

    _git(root, "add", ".")
    _git(root, "commit", "-m", "init synthetic repo")
    return _git(root, "rev-parse", "HEAD")


def _write_valid_ua(root: Path, commit_hash: str) -> None:
    ua = root / ".ua"
    ua.mkdir(exist_ok=True)
    (ua / ".understandignore").write_text(
        "outputs/\nsites/viral-replication-workbench/dist/\n",
        encoding="utf-8",
    )
    (ua / "meta.json").write_text(
        json.dumps(
            {
                "gitCommitHash": commit_hash,
                "lastAnalyzedAt": "2026-12-26T00:00:00Z",
                "analyzedFiles": 2,
            }
        ),
        encoding="utf-8",
    )
    (ua / "knowledge-graph.json").write_text(
        json.dumps(
            {
                "nodes": [
                    {
                        "id": "file:safe_projection",
                        "filePath": "apps/api/app/domain/common/safe_projection.py",
                    },
                    {
                        "id": "file:platform_tokens",
                        "filePath": "apps/web/src/styles/platform-tokens.css",
                    },
                ],
                "edges": [
                    {
                        "source": "file:safe_projection",
                        "target": "file:platform_tokens",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )


class DocConsistencyTests(unittest.TestCase):
    def test_clean_repo_and_valid_ua_pass_strict_head(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base_sha = _init_synthetic_repo(root)
            _write_valid_ua(root, base_sha)
            _git(root, "add", ".ua")
            _git(root, "commit", "-m", "add ua graph")

            self.assertEqual(
                checker.main(["--repo-root", str(root), "--check-ua", "--strict-head"]),
                0,
            )

    def test_sensitive_metadata_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _init_synthetic_repo(root)
            bad_doc = root / "docs" / "operations" / "runbook.md"
            bad_doc.write_text(
                "# Bad\n\nRun `ssh -p 22222` with `secret.pem` and `/opt/sv-agent/ops/run.py`.\n",
                encoding="utf-8",
            )

            findings = checker.check_sensitive_metadata(root)
            self.assertTrue(findings)
            messages = "\n".join(f.format() for f in findings)
            self.assertIn("ssh_port_flag", messages)
            self.assertIn("pem_filename", messages)
            self.assertIn("host_ops_path", messages)
            self.assertEqual(checker.main(["--repo-root", str(root)]), 1)

    def test_broken_markdown_link_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _init_synthetic_repo(root)
            (root / "README.md").write_text(
                "# Demo\n\nBroken [missing](docs/does-not-exist.md).\n",
                encoding="utf-8",
            )

            findings = checker.check_markdown_links(root)
            self.assertEqual(len(findings), 1)
            self.assertIn("docs/does-not-exist.md", findings[0].message)

    def test_ua_graph_rejects_outputs_stale_path_duplicate_dangling_and_missing_runtime(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base_sha = _init_synthetic_repo(root)
            ua = root / ".ua"
            ua.mkdir()
            (ua / ".understandignore").write_text("# outputs/\n", encoding="utf-8")
            (ua / "meta.json").write_text(
                json.dumps(
                    {
                        "gitCommitHash": base_sha,
                        "lastAnalyzedAt": "2026-12-26T00:00:00Z",
                        "analyzedFiles": 3,
                    }
                ),
                encoding="utf-8",
            )
            (ua / "knowledge-graph.json").write_text(
                json.dumps(
                    {
                        "nodes": [
                            {"id": "dup", "filePath": "outputs/private/sample.md"},
                            {"id": "dup", "filePath": "deleted/old.py"},
                        ],
                        "edges": [{"source": "dup", "target": "nonexistent"}],
                    }
                ),
                encoding="utf-8",
            )

            findings = checker.check_ua_graph(root, strict_head=True)
            joined = "\n".join(f.message for f in findings)
            self.assertIn("duplicate node id", joined)
            self.assertIn("dangling edge", joined)
            self.assertIn("missing in HEAD", joined)
            self.assertIn("forbidden excluded path", joined)
            self.assertIn("safe_projection.py", joined)
            self.assertIn("missing required active ignore pattern", joined)

    def test_ua_strict_head_fails_when_code_changed_after_scan(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base_sha = _init_synthetic_repo(root)
            _write_valid_ua(root, base_sha)
            _git(root, "add", ".ua")
            _git(root, "commit", "-m", "add ua graph")
            (root / "docs" / "guide.md").write_text("# Updated\n", encoding="utf-8")
            _git(root, "add", "docs/guide.md")
            _git(root, "commit", "-m", "non-ua change")

            # Non-strict mode still passes structural/path validity.
            self.assertEqual(checker.check_ua_graph(root, strict_head=False), [])
            # Strict mode catches the non-.ua commit after meta.json.gitCommitHash.
            strict_findings = checker.check_ua_graph(root, strict_head=True)
            self.assertEqual(len(strict_findings), 1)
            self.assertIn("graph stale", strict_findings[0].message)


if __name__ == "__main__":
    unittest.main()
