"""Static validation for Prometheus alerting rules under infra/observability/."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[4]
ALERTS_FILE = REPO_ROOT / "infra" / "observability" / "alerts.yml"
ALERTS_TEST_FILE = REPO_ROOT / "infra" / "observability" / "alerts_test.yml"


def _duration_to_seconds(raw: str) -> int:
    match = re.fullmatch(r"(\d+)([smh])", raw.strip())
    assert match is not None, f"Unsupported Prometheus duration: {raw}"
    value, unit = int(match.group(1)), match.group(2)
    return value * {"s": 1, "m": 60, "h": 3600}[unit]


def test_alert_rules_cover_all_dependencies_and_fire_within_one_minute() -> None:
    data = yaml.safe_load(ALERTS_FILE.read_text(encoding="utf-8"))
    rules = [rule for group in data["groups"] for rule in group["rules"]]
    by_name = {rule["alert"]: rule for rule in rules}

    expected_alerts = {
        "SvAgentReadinessDown",
        "SvAgentPostgresDown",
        "SvAgentAlembicSchemaBehind",
        "SvAgentRedisDown",
        "SvAgentCeleryWorkerDown",
        "SvAgentEncryptionKeyInvalid",
        "SvAgentDiskNotWritable",
        "SvAgentObjectStoreDown",
        "SvAgentPaidCallsKillSwitchActive",
        "SvAgentHighHttp5xxRate",
        "SvAgentOutboxDeadLettersIncreasing",
        "SvAgentReconcilerStale",
        "SvAgentWorkerTaskFailures",
    }
    assert expected_alerts <= set(by_name)

    for name, rule in by_name.items():
        seconds = _duration_to_seconds(rule["for"])
        assert seconds <= 60, f"Alert {name} for={rule['for']} exceeds 1m SLO (DEC-M3-08)"

    test_data = yaml.safe_load(ALERTS_TEST_FILE.read_text(encoding="utf-8"))
    assert test_data["evaluation_interval"] == "15s"
    assert len(test_data["tests"]) >= 1
    tested_alerts = {
        item["alertname"]
        for test_case in test_data["tests"]
        for item in test_case["alert_rule_test"]
    }
    assert {
        "SvAgentReadinessDown",
        "SvAgentPostgresDown",
        "SvAgentAlembicSchemaBehind",
        "SvAgentRedisDown",
        "SvAgentCeleryWorkerDown",
        "SvAgentEncryptionKeyInvalid",
        "SvAgentDiskNotWritable",
        "SvAgentObjectStoreDown",
        "SvAgentPaidCallsKillSwitchActive",
        "SvAgentOutboxDeadLettersIncreasing",
        "SvAgentReconcilerStale",
        "SvAgentWorkerTaskFailures",
    } <= tested_alerts
