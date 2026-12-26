from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.ci.scan_seller_sanitization import (
    build_extra_neutrality_rules,
    load_soul_rules,
    run_scan,
    scan_text,
)

from tests.contracts.loader import get_soul_contracts_root, load_contract_json

CONTRACT_FILE = "docs/contracts/sage-d04-05-seller-sanitization-v1.json"


def _sample_text(entry: dict[str, object]) -> str:
    if isinstance(entry.get("sample_text"), str):
        return str(entry["sample_text"])
    segments = entry.get("sample_segments")
    if isinstance(segments, list):
        return "".join(str(part) for part in segments)
    raise AssertionError(f"Sample has neither sample_text nor sample_segments: {entry!r}")


def test_d04_05_clean_and_blocked_samples_match_pinned_contract() -> None:
    contract = load_contract_json(CONTRACT_FILE)
    rules = load_soul_rules(get_soul_contracts_root())
    assert len(rules) == len(contract["rules"]) == 24

    for clean in contract["clean_samples"]:
        findings = scan_text(clean["sample_text"], rules, surface=clean["id"])
        assert findings == [], f"Clean sample {clean['id']} triggered {findings}"

    for blocked in contract["blocked_samples"]:
        findings = scan_text(_sample_text(blocked), rules, surface=blocked["id"])
        found_ids = {item.rule_id for item in findings}
        for expected_id in blocked["expected_rule_ids"]:
            assert expected_id in found_ids, (
                f"Blocked sample {blocked['id']} missed {expected_id}; got {sorted(found_ids)}"
            )


def test_d04_05_negative_injection_catches_forbidden_terms_and_classifies_warnings() -> None:
    all_rules = (*load_soul_rules(get_soul_contracts_root()), *build_extra_neutrality_rules())
    injected = "Legacy SV-Agent ST-03 ORV-20261226-001 Momcozy FactFrame over MCP"
    findings = scan_text(injected, all_rules, surface="negative-injection")
    by_id = {item.rule_id: item.severity for item in findings}
    assert by_id["RULE-LEGACY-AGENT-BRAND"] == "hard_block"
    assert by_id["RULE-STORE-ROUTE-CODE"] == "hard_block"
    assert by_id["RULE-OFFICIAL-REVIEW-ID"] == "hard_block"
    assert by_id["EXTRA-MOMCOZY"] == "hard_block"
    assert by_id["EXTRA-FACTFRAME"] == "hard_block"
    assert by_id["RULE-INTERNAL-PROTOCOL-JARGON"] == "ui_warning"


def test_d04_05_scanner_zero_hard_blocks_across_seller_surfaces() -> None:
    dist_dir = REPO_ROOT / "apps" / "web" / "dist"
    report = run_scan(
        soul_root=get_soul_contracts_root(),
        web_dist=dist_dir if dist_dir.is_dir() else None,
        include_backend_surfaces=True,
    )
    assert report.soul_rule_count == 24
    assert len(report.scanned_surfaces) >= 8
    assert report.hard_blocks == (), f"Unexpected hard_block findings: {report.hard_blocks!r}"
