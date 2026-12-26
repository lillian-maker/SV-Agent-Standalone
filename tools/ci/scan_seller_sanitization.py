"""D04-05 seller-facing sanitization & debranding scanner (fail-closed CI gate).

Dynamically loads the 24 pinned rules from Sage-Native-soul's
``docs/contracts/sage-d04-05-seller-sanitization-v1.json`` (never hand-copied)
and adds repository-level seller-neutrality checks for legacy brand/client
identifiers that must not reach seller-facing surfaces.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

REPO_ROOT = Path(__file__).resolve().parents[2]
CONTRACT_REL_PATH = "docs/contracts/sage-d04-05-seller-sanitization-v1.json"
WEB_DIST_SUFFIXES = frozenset(
    {".html", ".js", ".mjs", ".css", ".json", ".svg", ".txt", ".webmanifest"}
)
DEFAULT_NGINX_CONFIGS: tuple[str, ...] = (
    "infra/nginx-console-location.conf",
    "infra/reverse-proxy.example.conf",
    "apps/web/nginx.conf",
)


@dataclass(frozen=True, slots=True)
class SanitizationRule:
    rule_id: str
    category: str
    severity: str
    pattern: re.Pattern[str]
    source: str  # "soul_d04_05" | "repo_neutrality"
    replacement_guidance: str = ""


@dataclass(frozen=True, slots=True)
class SanitizationFinding:
    rule_id: str
    severity: str
    surface: str
    source: str
    match: str
    snippet: str


@dataclass(frozen=True, slots=True)
class ScanReport:
    hard_blocks: tuple[SanitizationFinding, ...]
    ui_warnings: tuple[SanitizationFinding, ...]
    scanned_surfaces: tuple[str, ...]
    soul_rule_count: int
    extra_rule_count: int


def _compile_flags(raw_flags: str) -> int:
    flags = 0
    if "i" in raw_flags:
        flags |= re.IGNORECASE
    if "m" in raw_flags:
        flags |= re.MULTILINE
    if "s" in raw_flags:
        flags |= re.DOTALL
    return flags


def load_d04_05_contract(soul_root: Path) -> dict[str, Any]:
    contract_path = soul_root.resolve() / CONTRACT_REL_PATH
    if not contract_path.is_file():
        raise FileNotFoundError(
            f"Missing D04-05 contract file: {contract_path}. "
            "Set SOUL_CONTRACTS_ROOT or pass --soul-root."
        )
    data = json.loads(contract_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("rules"), list):
        raise TypeError(f"Invalid D04-05 contract structure: {contract_path}")
    return data


def load_soul_rules(soul_root: Path) -> tuple[SanitizationRule, ...]:
    contract = load_d04_05_contract(soul_root)
    compiled: list[SanitizationRule] = []
    for row in contract["rules"]:
        if not isinstance(row, dict):
            raise TypeError(f"Malformed D04-05 rule entry: {row!r}")
        compiled.append(
            SanitizationRule(
                rule_id=str(row["rule_id"]),
                category=str(row.get("category", "")),
                severity=str(row["severity"]),
                pattern=re.compile(
                    str(row["pattern"]), _compile_flags(str(row.get("flags", "")))
                ),
                source="soul_d04_05",
                replacement_guidance=str(row.get("replacement_guidance", "")),
            )
        )
    return tuple(compiled)


def build_extra_neutrality_rules() -> tuple[SanitizationRule, ...]:
    specs: tuple[tuple[str, str, int], ...] = (
        ("EXTRA-FACTFRAME", r"\bFactFrame\b", re.IGNORECASE),
        (
            "EXTRA-REVERSE-ENGINEER-MODE",
            r"\bReverse[-_\s]+Engineer[-_\s]+Mode\b",
            re.IGNORECASE,
        ),
        ("EXTRA-MOMCOZY", r"\bMomcozy\b", re.IGNORECASE),
        ("EXTRA-MAGPIE", r"\bMagpie\b", re.IGNORECASE),
        ("EXTRA-LUTEOS", r"\bluteos\b", re.IGNORECASE),
        ("EXTRA-OUMOMO", r"\boumomo\b", re.IGNORECASE),
        (
            "EXTRA-CLOUD-POLICY",
            r"\b(?:QcloudFinanceReadOnlyAccess|DescribeBillSummaryByProduct)\b",
            0,
        ),
        ("EXTRA-SV-AGENT-CI", r"\bsv-agent\b", re.IGNORECASE),
    )
    return tuple(
        SanitizationRule(
            rule_id=rule_id,
            category="repo_seller_neutrality",
            severity="hard_block",
            pattern=re.compile(pattern, flags),
            source="repo_neutrality",
            replacement_guidance="Remove legacy brand, client, or cloud-policy identifiers from seller surfaces.",
        )
        for rule_id, pattern, flags in specs
    )


def _snippet(text: str, start: int, end: int, radius: int = 36) -> str:
    left = max(0, start - radius)
    right = min(len(text), end + radius)
    return text[left:right].replace("\n", " ").replace("\r", " ")


def scan_text(
    text: str,
    rules: Sequence[SanitizationRule],
    *,
    surface: str,
) -> list[SanitizationFinding]:
    findings: list[SanitizationFinding] = []
    for rule in rules:
        for match in rule.pattern.finditer(text):
            findings.append(
                SanitizationFinding(
                    rule_id=rule.rule_id,
                    severity=rule.severity,
                    surface=surface,
                    source=rule.source,
                    match=match.group(0),
                    snippet=_snippet(text, match.start(), match.end()),
                )
            )
    return findings


def scan_web_dist(
    dist_dir: Path,
    rules: Sequence[SanitizationRule],
) -> tuple[list[SanitizationFinding], list[str]]:
    if not dist_dir.is_dir():
        raise FileNotFoundError(
            f"Frontend dist directory does not exist: {dist_dir}. "
            "Build apps/web before running the D04-05 scanner."
        )
    files = sorted(
        path
        for path in dist_dir.rglob("*")
        if path.is_file() and path.suffix.lower() in WEB_DIST_SUFFIXES
    )
    if not files:
        raise FileNotFoundError(
            f"Frontend dist directory contains no scannable files: {dist_dir}."
        )
    findings: list[SanitizationFinding] = []
    surfaces: list[str] = []
    for path in files:
        rel = f"web-dist:{path.relative_to(dist_dir)}"
        surfaces.append(rel)
        findings.extend(
            scan_text(
                path.read_text(encoding="utf-8", errors="ignore"), rules, surface=rel
            )
        )
    return findings, surfaces


def _collect_openapi_findings(
    rules: Sequence[SanitizationRule],
) -> tuple[list[SanitizationFinding], list[str]]:
    from app.main import create_app

    app = create_app()
    payload = json.dumps(app.openapi(), ensure_ascii=False)
    surface = "openapi:schema"
    return scan_text(payload, rules, surface=surface), [surface]


def _collect_api_response_findings(
    rules: Sequence[SanitizationRule],
) -> tuple[list[SanitizationFinding], list[str]]:
    import httpx
    from app.api.routes import billing as billing_routes
    from app.main import create_app

    findings: list[SanitizationFinding] = []
    surfaces: list[str] = []

    async def _probe() -> list[tuple[str, str]]:
        samples: list[tuple[str, str]] = []
        app = create_app()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://sanitization-check",
        ) as client:
            for path in (
                "/health/live",
                "/api/v1/video-scenes",
                "/api/desktop/v1/products",
                "/api/v1/products",
                "/api/v1/sv-agent/tasks",
            ):
                resp = await client.get(path)
                samples.append((f"api:{path}({resp.status_code})", resp.text))
        return samples

    for surface, body in asyncio.run(_probe()):
        surfaces.append(surface)
        findings.extend(scan_text(body, rules, surface=surface))

    billing_surface = "api:billing._PERMISSION_DETAIL"
    surfaces.append(billing_surface)
    findings.extend(
        scan_text(billing_routes._PERMISSION_DETAIL, rules, surface=billing_surface)
    )

    lab_path = (
        REPO_ROOT
        / "apps"
        / "api"
        / "app"
        / "application"
        / "creative_comparison_lab.py"
    )
    if lab_path.is_file():
        lab_surface = "app:creative_comparison_lab.source_reference"
        refs = re.findall(
            r'source_reference="([^"]+)"', lab_path.read_text(encoding="utf-8")
        )
        surfaces.append(lab_surface)
        findings.extend(scan_text("\n".join(refs), rules, surface=lab_surface))

    return findings, surfaces


def _collect_object_key_findings(
    rules: Sequence[SanitizationRule],
) -> tuple[list[SanitizationFinding], list[str]]:
    from app.adapters.storage.tenant_paths import (
        tenant_motion_reference_relative_path,
        tenant_project_relative_prefix,
    )
    from app.domain.common.product_identity import load_product_identity

    identity = load_product_identity()
    sample_tenant = UUID("11111111-1111-4111-8111-111111111191")
    sample_project = UUID("11111111-1111-4111-8111-111111111192")
    values = [
        identity.default_cos_prefix,
        tenant_project_relative_prefix(sample_tenant, sample_project),
        tenant_motion_reference_relative_path(sample_tenant, f"{'a' * 64}.mp4"),
    ]
    surface = "storage:object_keys"
    return scan_text("\n".join(values), rules, surface=surface), [surface]


def _collect_nginx_findings(
    soul_rules: Sequence[SanitizationRule],
    nginx_paths: Iterable[Path],
) -> tuple[list[SanitizationFinding], list[str]]:
    # Nginx configs legitimately contain internal Docker DNS upstream aliases
    # (e.g. sv-agent-api / sv-agent-web), so only Soul D04-05 rules apply here.
    findings: list[SanitizationFinding] = []
    surfaces: list[str] = []
    for path in nginx_paths:
        if not path.is_file():
            continue
        rel = (
            f"nginx:{path.relative_to(REPO_ROOT)}"
            if path.is_relative_to(REPO_ROOT)
            else f"nginx:{path}"
        )
        surfaces.append(rel)
        findings.extend(
            scan_text(
                path.read_text(encoding="utf-8", errors="ignore"),
                soul_rules,
                surface=rel,
            )
        )
    return findings, surfaces


def _ensure_api_importable() -> None:
    api_dir = str(REPO_ROOT / "apps" / "api")
    if api_dir not in sys.path:
        sys.path.insert(0, api_dir)


def run_scan(
    *,
    soul_root: Path,
    web_dist: Path | None = None,
    include_backend_surfaces: bool = True,
    nginx_configs: Sequence[Path] | None = None,
) -> ScanReport:
    soul_rules = load_soul_rules(soul_root)
    extra_rules = build_extra_neutrality_rules()
    all_rules = (*soul_rules, *extra_rules)

    all_findings: list[SanitizationFinding] = []
    surfaces: list[str] = []

    if web_dist is not None:
        dist_findings, dist_surfaces = scan_web_dist(web_dist, all_rules)
        all_findings.extend(dist_findings)
        surfaces.extend(dist_surfaces)

    if include_backend_surfaces:
        _ensure_api_importable()
        for collector in (
            _collect_openapi_findings,
            _collect_api_response_findings,
            _collect_object_key_findings,
        ):
            found, scanned = collector(all_rules)
            all_findings.extend(found)
            surfaces.extend(scanned)

    target_nginx = (
        tuple(nginx_configs)
        if nginx_configs is not None
        else tuple(REPO_ROOT / rel for rel in DEFAULT_NGINX_CONFIGS)
    )
    nginx_findings, nginx_surfaces = _collect_nginx_findings(soul_rules, target_nginx)
    all_findings.extend(nginx_findings)
    surfaces.extend(nginx_surfaces)

    hard_blocks = tuple(f for f in all_findings if f.severity == "hard_block")
    ui_warnings = tuple(f for f in all_findings if f.severity != "hard_block")
    return ScanReport(
        hard_blocks=hard_blocks,
        ui_warnings=ui_warnings,
        scanned_surfaces=tuple(surfaces),
        soul_rule_count=len(soul_rules),
        extra_rule_count=len(extra_rules),
    )


def _format_summary_markdown(report: ScanReport) -> str:
    lines = [
        "### D04-05 seller sanitization scan",
        f"- Rules loaded: {report.soul_rule_count} (Soul D04-05) + {report.extra_rule_count} (repo neutrality)",
        f"- Surfaces scanned: {len(report.scanned_surfaces)}",
        f"- `hard_block` findings: **{len(report.hard_blocks)}**",
        f"- `ui_warning` findings: **{len(report.ui_warnings)}** (non-blocking)",
    ]
    if report.hard_blocks:
        lines.append("")
        lines.append("| Rule | Surface | Match |")
        lines.append("| --- | --- | --- |")
        for item in report.hard_blocks[:50]:
            lines.append(f"| `{item.rule_id}` | `{item.surface}` | `{item.match}` |")
    if report.ui_warnings:
        lines.append("")
        lines.append("Warnings:")
        for item in report.ui_warnings[:50]:
            lines.append(f"- `{item.rule_id}` on `{item.surface}`: `{item.match}`")
    return "\n".join(lines) + "\n"


def _resolve_soul_root(explicit: str | None) -> Path:
    raw = (explicit or os.environ.get("SOUL_CONTRACTS_ROOT", "")).strip()
    if not raw:
        raise FileNotFoundError(
            "SOUL_CONTRACTS_ROOT is not set and --soul-root was not provided."
        )
    return Path(raw).resolve()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Scan seller-facing surfaces against D04-05 rules."
    )
    parser.add_argument(
        "--soul-root", default=None, help="Path to Sage-Native-soul root."
    )
    parser.add_argument(
        "--web-dist",
        default=None,
        help="Path to built frontend dist directory (fail-closed if missing/empty).",
    )
    parser.add_argument(
        "--skip-backend",
        action="store_true",
        help="Skip OpenAPI, API response, and object key checks.",
    )
    parser.add_argument(
        "--summary-file", default=None, help="Append markdown summary to file."
    )
    parser.add_argument("--json-out", default=None, help="Write JSON report to file.")
    args = parser.parse_args(argv)

    try:
        soul_root = _resolve_soul_root(args.soul_root)
        web_dist = Path(args.web_dist).resolve() if args.web_dist else None
        report = run_scan(
            soul_root=soul_root,
            web_dist=web_dist,
            include_backend_surfaces=not args.skip_backend,
        )
    except (FileNotFoundError, TypeError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    markdown = _format_summary_markdown(report)
    print(markdown)
    if args.summary_file:
        summary_path = Path(args.summary_file)
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        with summary_path.open("a", encoding="utf-8") as handle:
            handle.write(markdown)
    if args.json_out:
        out_path = Path(args.json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps(
                {
                    "soul_rule_count": report.soul_rule_count,
                    "extra_rule_count": report.extra_rule_count,
                    "scanned_surface_count": len(report.scanned_surfaces),
                    "hard_blocks": [
                        {
                            "rule_id": f.rule_id,
                            "severity": f.severity,
                            "surface": f.surface,
                            "match": f.match,
                            "snippet": f.snippet,
                        }
                        for f in report.hard_blocks
                    ],
                    "ui_warnings": [
                        {
                            "rule_id": f.rule_id,
                            "severity": f.severity,
                            "surface": f.surface,
                            "match": f.match,
                            "snippet": f.snippet,
                        }
                        for f in report.ui_warnings
                    ],
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    if report.hard_blocks:
        print(
            f"FAIL: {len(report.hard_blocks)} hard_block finding(s) detected.",
            file=sys.stderr,
        )
        return 1
    print(
        f"PASS: 0 hard_block findings ({len(report.ui_warnings)} ui_warning).",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
