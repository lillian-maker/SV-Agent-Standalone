from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]

SENSITIVE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("ssh_port_flag", re.compile(r"\bssh\s+-p\b", re.IGNORECASE)),
    ("pem_filename", re.compile(r"\.pem\b", re.IGNORECASE)),
    ("legacy_domain", re.compile(r"video\.luteos\.com", re.IGNORECASE)),
    ("deprecated_domain", re.compile(r"lute-tlz-dddd\.top", re.IGNORECASE)),
    ("edge_network_name", re.compile(r"lighthouse_ai_video_net", re.IGNORECASE)),
    ("host_ops_path", re.compile(r"/opt/sv-agent/", re.IGNORECASE)),
    ("legacy_web_path", re.compile(r"/opt/ai-video/", re.IGNORECASE)),
    ("legacy_tmp_walk", re.compile(r"/tmp/ux-walk-6d/", re.IGNORECASE)),
    ("prod_bucket_appid", re.compile(r"sv-agent-prod-\d+")),
    ("cos_appid", re.compile(r"\b1258252677\b")),
    ("ssh_port_literal", re.compile(r"\b22222\b")),
    ("legacy_cookie_token", re.compile(r"\bpublic-studio\b")),
)

OPS_ONLY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("non_loopback_ipv4", re.compile(r"\b(?!127\.0\.0\.1\b)(?:\d{1,3}\.){3}\d{1,3}\b")),
    ("operator_handle", re.compile(r"\bzhoujian\b", re.IGNORECASE)),
)

EXCLUDED_DOC_PREFIXES = (
    "docs/archive/",
    "docs/reports/",
    "outputs/",
    ".audit/",
    "sites/viral-replication-workbench/dist/",
)

LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
REQUIRED_KG_RUNTIME_FILES = (
    "apps/api/app/domain/common/safe_projection.py",
    "apps/web/src/styles/platform-tokens.css",
)
FORBIDDEN_KG_PREFIXES = (
    "outputs/",
    "sites/viral-replication-workbench/dist/",
)
REQUIRED_UNDERSTANDIGNORE_ENTRIES = (
    "outputs/",
    "sites/viral-replication-workbench/dist/",
)


@dataclass(frozen=True)
class Finding:
    check: str
    path: str
    line: int
    message: str

    def format(self) -> str:
        loc = f"{self.path}:{self.line}" if self.line > 0 else self.path
        return f"[{self.check}] {loc}: {self.message}"


def _git_tracked_files(repo_root: Path) -> set[str]:
    result = subprocess.run(
        ["git", "-C", str(repo_root), "ls-tree", "-r", "--name-only", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return set()
    return {line.strip() for line in result.stdout.splitlines() if line.strip()}


def _is_living_doc(rel_path: str) -> bool:
    if any(rel_path.startswith(prefix) for prefix in EXCLUDED_DOC_PREFIXES):
        return False
    if rel_path in {"README.md", "AGENTS.md", "CONTEXT-MAP.md"}:
        return True
    if rel_path.startswith("docs/") and rel_path.endswith(".md"):
        return True
    return rel_path.endswith(("/README.md", "/AGENTS.md"))


def iter_living_docs(repo_root: Path, exclude_paths: set[str]) -> list[str]:
    found: set[str] = set()
    for tracked in _git_tracked_files(repo_root):
        if _is_living_doc(tracked) and tracked not in exclude_paths:
            found.add(tracked)
    # Include newly added working-tree markdown files not yet committed.
    for top in ("README.md", "AGENTS.md", "CONTEXT-MAP.md"):
        if (repo_root / top).is_file() and top not in exclude_paths:
            found.add(top)
    docs_dir = repo_root / "docs"
    if docs_dir.is_dir():
        for p in docs_dir.rglob("*.md"):
            rel = p.relative_to(repo_root).as_posix()
            if _is_living_doc(rel) and rel not in exclude_paths:
                found.add(rel)
    for pattern in ("tools/*/README.md", "tools/*/AGENTS.md", "sites/*/README.md"):
        for p in repo_root.glob(pattern):
            rel = p.relative_to(repo_root).as_posix()
            if _is_living_doc(rel) and rel not in exclude_paths:
                found.add(rel)
    return sorted(found)


def check_sensitive_metadata(
    repo_root: Path,
    *,
    exclude_paths: set[str] | None = None,
) -> list[Finding]:
    excluded = exclude_paths or set()
    findings: list[Finding] = []
    for rel_path in iter_living_docs(repo_root, excluded):
        full_path = repo_root / rel_path
        if not full_path.is_file():
            continue
        text = full_path.read_text(encoding="utf-8", errors="replace")
        is_ops_doc = rel_path.startswith("docs/operations/")
        patterns = SENSITIVE_PATTERNS + (OPS_ONLY_PATTERNS if is_ops_doc else ())
        for line_no, line in enumerate(text.splitlines(), 1):
            for label, rx in patterns:
                if rx.search(line):
                    findings.append(
                        Finding(
                            check="sensitive-metadata",
                            path=rel_path,
                            line=line_no,
                            message=f"matched forbidden pattern '{label}'",
                        )
                    )
    return findings


def _strip_fenced_code_blocks(lines: list[str]) -> list[tuple[int, str]]:
    visible: list[tuple[int, str]] = []
    in_fence = False
    for line_no, line in enumerate(lines, 1):
        stripped = line.lstrip()
        if stripped.startswith(("```", "~~~")):
            in_fence = not in_fence
            continue
        if not in_fence:
            visible.append((line_no, line))
    return visible


def _normalize_link_target(raw: str) -> str | None:
    target = raw.strip()
    if not target:
        return None
    if target.startswith("<") and ">" in target:
        target = target[1 : target.index(">")].strip()
    else:
        target = target.split()[0]
    if target.startswith(("#", "http://", "https://", "mailto:", "file://", "sage://")):
        return None
    target = target.split("#", 1)[0].split("?", 1)[0]
    return target or None


def check_markdown_links(
    repo_root: Path,
    *,
    exclude_paths: set[str] | None = None,
) -> list[Finding]:
    excluded = exclude_paths or set()
    tracked = _git_tracked_files(repo_root)
    link_roots = (
        "README.md",
        "AGENTS.md",
        "docs/index.md",
    )
    doc_paths: set[str] = set()
    for p in iter_living_docs(repo_root, excluded):
        if p in link_roots or p.startswith(
            (
                "docs/operations/",
                "docs/product/",
                "docs/architecture/",
                "docs/adr/",
                "docs/development/",
            )
        ):
            doc_paths.add(p)

    findings: list[Finding] = []
    for rel_path in sorted(doc_paths):
        full_path = repo_root / rel_path
        if not full_path.is_file():
            continue
        lines = full_path.read_text(encoding="utf-8", errors="replace").splitlines()
        doc_dir = full_path.parent
        for line_no, line in _strip_fenced_code_blocks(lines):
            for match in LINK_RE.finditer(line):
                target = _normalize_link_target(match.group(1))
                if target is None:
                    continue
                resolved = (doc_dir / target).resolve()
                try:
                    rel_target = resolved.relative_to(repo_root.resolve()).as_posix()
                except ValueError:
                    findings.append(
                        Finding(
                            check="markdown-link",
                            path=rel_path,
                            line=line_no,
                            message=f"relative link escapes repo root: '{target}'",
                        )
                    )
                    continue
                exists_on_disk = resolved.exists()
                exists_in_tree = rel_target in tracked or any(
                    item.startswith(rel_target.rstrip("/") + "/") for item in tracked
                )
                if not exists_on_disk and not exists_in_tree:
                    findings.append(
                        Finding(
                            check="markdown-link",
                            path=rel_path,
                            line=line_no,
                            message=f"broken relative link: '{target}' -> '{rel_target}'",
                        )
                    )
    return findings


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _active_ignore_patterns(ignore_path: Path) -> set[str]:
    patterns: set[str] = set()
    for raw in ignore_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        patterns.add(line)
    return patterns


def check_ua_graph(
    repo_root: Path,
    *,
    strict_head: bool = False,
) -> list[Finding]:
    findings: list[Finding] = []
    ua_dir = repo_root / ".ua"
    meta_path = ua_dir / "meta.json"
    kg_path = ua_dir / "knowledge-graph.json"
    ignore_path = ua_dir / ".understandignore"

    for required in (meta_path, kg_path, ignore_path):
        if not required.is_file():
            findings.append(
                Finding(
                    check="ua-graph",
                    path=required.relative_to(repo_root).as_posix(),
                    line=0,
                    message="missing required .ua file",
                )
            )
    if findings:
        return findings

    try:
        meta = _load_json(meta_path)
    except json.JSONDecodeError as exc:
        return [Finding("ua-graph", ".ua/meta.json", 0, f"invalid JSON: {exc}")]

    for key in ("gitCommitHash", "lastAnalyzedAt", "analyzedFiles"):
        if key not in meta or meta[key] in (None, ""):
            findings.append(
                Finding(
                    "ua-graph", ".ua/meta.json", 0, f"missing required field '{key}'"
                )
            )

    try:
        kg = _load_json(kg_path)
    except json.JSONDecodeError as exc:
        return findings + [
            Finding("ua-graph", ".ua/knowledge-graph.json", 0, f"invalid JSON: {exc}")
        ]

    nodes = kg.get("nodes", [])
    edges = kg.get("edges", [])
    if not isinstance(nodes, list) or not isinstance(edges, list):
        return findings + [
            Finding(
                "ua-graph", ".ua/knowledge-graph.json", 0, "nodes/edges must be lists"
            )
        ]

    node_id_counts: Counter[str] = Counter()
    node_ids: set[str] = set()
    kg_file_paths: set[str] = set()
    for node in nodes:
        if not isinstance(node, dict):
            continue
        node_id = node.get("id")
        if isinstance(node_id, str) and node_id:
            node_id_counts[node_id] += 1
            node_ids.add(node_id)
        fp = node.get("filePath") or node.get("file") or node.get("path")
        if isinstance(fp, str) and fp:
            kg_file_paths.add(fp.replace("\\", "/"))

    for dup_id, count in sorted(node_id_counts.items()):
        if count > 1:
            findings.append(
                Finding(
                    "ua-graph",
                    ".ua/knowledge-graph.json",
                    0,
                    f"duplicate node id '{dup_id}' ({count} occurrences)",
                )
            )

    dangling_edges = 0
    for edge in edges:
        if not isinstance(edge, dict):
            continue
        src = edge.get("source")
        dst = edge.get("target")
        if src not in node_ids or dst not in node_ids:
            dangling_edges += 1
    if dangling_edges:
        findings.append(
            Finding(
                "ua-graph",
                ".ua/knowledge-graph.json",
                0,
                f"{dangling_edges} dangling edge(s) reference missing node id",
            )
        )

    tracked = _git_tracked_files(repo_root)
    missing_in_head = sorted(fp for fp in kg_file_paths if fp not in tracked)
    if missing_in_head:
        sample = ", ".join(missing_in_head[:5])
        findings.append(
            Finding(
                "ua-graph",
                ".ua/knowledge-graph.json",
                0,
                f"{len(missing_in_head)} stale filePath(s) missing in HEAD (e.g. {sample})",
            )
        )

    forbidden_hits = sorted(
        fp
        for fp in kg_file_paths
        if any(fp.startswith(prefix) for prefix in FORBIDDEN_KG_PREFIXES)
    )
    if forbidden_hits:
        sample = ", ".join(forbidden_hits[:5])
        findings.append(
            Finding(
                "ua-graph",
                ".ua/knowledge-graph.json",
                0,
                f"{len(forbidden_hits)} forbidden excluded path(s) in graph (e.g. {sample})",
            )
        )

    for req_file in REQUIRED_KG_RUNTIME_FILES:
        if req_file in tracked and req_file not in kg_file_paths:
            findings.append(
                Finding(
                    "ua-graph",
                    ".ua/knowledge-graph.json",
                    0,
                    f"required runtime file missing from graph: '{req_file}'",
                )
            )

    ignore_patterns = _active_ignore_patterns(ignore_path)
    for req_pat in REQUIRED_UNDERSTANDIGNORE_ENTRIES:
        if req_pat not in ignore_patterns:
            findings.append(
                Finding(
                    "ua-graph",
                    ".ua/.understandignore",
                    0,
                    f"missing required active ignore pattern: '{req_pat}'",
                )
            )

    if strict_head:
        commit_hash = str(meta.get("gitCommitHash", "")).strip()
        if not re.fullmatch(r"[0-9a-f]{7,40}", commit_hash):
            findings.append(
                Finding(
                    "ua-graph",
                    ".ua/meta.json",
                    0,
                    f"invalid gitCommitHash format: '{commit_hash}'",
                )
            )
        else:
            anc = subprocess.run(
                [
                    "git",
                    "-C",
                    str(repo_root),
                    "merge-base",
                    "--is-ancestor",
                    commit_hash,
                    "HEAD",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            if anc.returncode != 0:
                findings.append(
                    Finding(
                        "ua-graph",
                        ".ua/meta.json",
                        0,
                        f"gitCommitHash '{commit_hash}' is not an ancestor of HEAD",
                    )
                )
            else:
                diff = subprocess.run(
                    [
                        "git",
                        "-C",
                        str(repo_root),
                        "diff",
                        "--name-only",
                        f"{commit_hash}..HEAD",
                    ],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                non_ua = sorted(
                    line.strip()
                    for line in diff.stdout.splitlines()
                    if line.strip() and not line.strip().startswith(".ua/")
                )
                if non_ua:
                    sample = ", ".join(non_ua[:5])
                    findings.append(
                        Finding(
                            "ua-graph",
                            ".ua/meta.json",
                            0,
                            f"graph stale: {len(non_ua)} non-.ua file(s) changed since {commit_hash[:12]} (e.g. {sample})",
                        )
                    )

    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check living documentation consistency, links, and optional .ua graph hygiene."
    )
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    parser.add_argument("--check-ua", action="store_true")
    parser.add_argument("--strict-head", action="store_true")
    parser.add_argument("--exclude-path", action="append", default=[])
    args = parser.parse_args(argv)

    repo_root = args.repo_root.resolve()
    excluded = {p.strip().replace("\\", "/") for p in args.exclude_path if p.strip()}

    findings: list[Finding] = []
    findings.extend(check_sensitive_metadata(repo_root, exclude_paths=excluded))
    findings.extend(check_markdown_links(repo_root, exclude_paths=excluded))
    if args.check_ua or args.strict_head:
        findings.extend(check_ua_graph(repo_root, strict_head=args.strict_head))

    if findings:
        for finding in findings:
            print(finding.format(), file=sys.stderr)
        print(f"DOC_CONSISTENCY_FAILED count={len(findings)}", file=sys.stderr)
        return 1

    scope = "docs+links+ua" if (args.check_ua or args.strict_head) else "docs+links"
    print(f"PASS: doc consistency check ({scope}, excluded={len(excluded)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
