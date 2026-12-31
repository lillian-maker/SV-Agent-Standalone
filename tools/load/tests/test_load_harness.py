"""Unit tests for tools/load (zero network, zero Docker, zero external API calls)."""

from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi.testclient import TestClient

from tools.load.d13_ticket import mint_d13_ticket
from tools.load.fake_provider import FakeProviderState, create_load_fake_app
from tools.load.metrics_utils import (
    analyze_soak_series,
    linear_slope,
    percentile,
    summarize_latencies,
    write_csv,
)
from tools.load.scenarios import parse_env_file


def test_percentile_and_summary() -> None:
    vals = [10.0, 20.0, 30.0, 40.0, 50.0]
    assert percentile([], 95) == 0.0
    assert percentile(vals, 0) == 10.0
    assert percentile(vals, 50) == 30.0
    assert percentile(vals, 100) == 50.0
    assert 45.0 < percentile(vals, 95) <= 50.0

    summary = summarize_latencies(
        scenario="demo",
        concurrency=5,
        latencies_ms=vals,
        status_counts={"200": 4, "429": 1},
        error_codes={"RATE_LIMIT": 1},
        duration_seconds=2.0,
    )
    assert summary.total_requests == 5
    assert summary.ok_requests == 4
    assert summary.error_requests == 1
    assert summary.rps == 2.5
    assert summary.p50_ms == 30.0


def test_linear_slope_and_soak_analysis() -> None:
    assert linear_slope([0.0], [1.0]) == 0.0
    assert abs(linear_slope([0.0, 1.0, 2.0], [10.0, 12.0, 14.0]) - 2.0) < 1e-9

    samples = [
        {"elapsed_s": 0, "mem": 100.0},
        {"elapsed_s": 1800, "mem": 105.0},
        {"elapsed_s": 3600, "mem": 110.0},
    ]
    res = analyze_soak_series(samples, metric_key="mem")
    assert res["count"] == 3.0
    assert res["peak"] == 110.0
    assert abs(res["slope_per_hour"] - 10.0) < 1e-3


def test_d13_ticket_mint_roundtrip() -> None:
    from app.domain.identity.web_session import parse_and_verify_d13_ticket

    secret = "v2-load-test-secret-0123456789abcdef"
    ticket = mint_d13_ticket(
        secret=secret,
        issuer="sage-load",
        audience="sv-agent-studio-load",
        subject="sub-123",
        acct_uuid="11111111-1111-4111-8111-111111111111",
        role="owner",
        ttl_seconds=60,
    )
    verified = parse_and_verify_d13_ticket(
        ticket,
        secrets_list=(secret.encode("utf-8"),),
        expected_issuer="sage-load",
        expected_audience="sv-agent-studio-load",
        max_ttl_seconds=120,
    )
    assert verified.subject == "sub-123"
    assert str(verified.acct_uuid) == "11111111-1111-4111-8111-111111111111"
    assert verified.role == "owner"


def test_fake_provider_control_stats_and_cos_mock() -> None:
    state = FakeProviderState(
        text_delay_ms=0,
        image_delay_ms=0,
        video_submit_delay_ms=0,
        video_poll_delay_ms=0,
        video_polls_until_done=2,
        tts_delay_ms=0,
        cos_delay_ms=0,
    )
    app = create_load_fake_app(issuer="http://fake-provider:8090", audience="sv-agent-load", state=state)
    client = TestClient(app)

    assert client.get("/health").status_code == 200
    assert client.get("/.well-known/jwks.json").status_code == 200

    # Video polling returns processing on poll 1, succeeded on poll 2.
    sub = client.post("/fake-provider/v1/wand/pixverse/text-to-video", json={})
    assert sub.status_code == 200
    tid = sub.json()["data"]["task_id"]
    p1 = client.get(f"/fake-provider/v1/wand/pixverse/tasks/{tid}").json()
    p2 = client.get(f"/fake-provider/v1/wand/pixverse/tasks/{tid}").json()
    assert p1["data"]["status"] == "processing"
    assert p2["data"]["status"] == "succeeded"

    # Local COS-v5 mock roundtrip + fault injection toggle.
    assert client.head("/").status_code == 200
    assert client.put("/cos-mock/test/a.bin", content=b"hello-v2").status_code == 200
    got = client.get("/cos-mock/test/a.bin")
    assert got.status_code == 200 and got.content == b"hello-v2"
    assert "test/a.bin" in client.get("/cos-mock-list?prefix=test/").json()["keys"]

    ctrl = client.post("/control", json={"cos_fail_status": 503})
    assert ctrl.status_code == 200
    assert client.head("/").status_code == 503
    client.post("/control", json={"cos_fail_status": 0})
    assert client.delete("/cos-mock/test/a.bin").status_code == 204
    assert client.get("/cos-mock/test/a.bin").status_code == 404

    stats = client.get("/stats").json()
    assert stats["counters"]["video.pixverse.submit"] == 1
    assert stats["counters"]["video.pixverse.poll"] == 2
    assert stats["counters"]["cos.put"] == 1


def test_parse_env_and_write_csv(tmp_path: Path) -> None:
    env_p = tmp_path / ".env"
    env_p.write_text('# comment\nA=1\nB="two"\nC=\'three\'\n', encoding="utf-8")
    parsed = parse_env_file(env_p)
    assert parsed == {"A": "1", "B": "two", "C": "three"}

    csv_p = tmp_path / "out.csv"
    write_csv(csv_p, [{"x": 1, "y": "a"}, {"x": 2, "z": 3}])
    text = csv_p.read_text(encoding="utf-8")
    assert "x,y,z" in text
    assert "2,,3" in text
    assert asyncio.iscoroutinefunction(create_load_fake_app) is False
