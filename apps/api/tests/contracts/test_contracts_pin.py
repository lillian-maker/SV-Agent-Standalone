from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.contracts.loader import (
    PIN_PATH,
    SOUL_PIN_REL,
    ContractRootError,
    get_soul_contracts_root,
    list_pinned_contracts,
    load_consumer_pin,
    load_contract_json,
    load_contract_text,
    sha256_hex,
)

EXPECTED_SOUL_COMMIT = "04204b9a39e9e3765475455989b1aaaade283d67"
EXPECTED_CONTRACT_COUNT = 44
SHA64_RE = re.compile(r"^[0-9a-f]{64}$")


def _run_verify_pin(pin_path: Path, soul_root: Path) -> subprocess.CompletedProcess[str]:
    node = shutil.which("node")
    assert node is not None, "node is required to execute Soul's verify-pin.mjs"
    script = soul_root / "scripts" / "dev" / "verify-pin.mjs"
    assert script.is_file(), f"verify-pin.mjs missing at {script}"
    return subprocess.run(
        [node, str(script), str(pin_path), str(soul_root)],
        capture_output=True,
        text=True,
        check=False,
    )


def _copy_soul_checkout(src: Path, dst: Path) -> None:
    shutil.copytree(src, dst, symlinks=True)


def test_consumer_pin_metadata_and_44_contracts() -> None:
    pin = load_consumer_pin()
    assert pin["pin_format"] == "sage-contracts-pin-v1.1"
    assert pin["contract_epoch"] == "1.4"
    assert pin["pin_state"] == "pinned"
    assert "soul_base_commit" not in pin
    assert pin["soul_commit"] == EXPECTED_SOUL_COMMIT

    contracts = pin["contracts"]
    assert isinstance(contracts, list)
    assert len(contracts) == EXPECTED_CONTRACT_COUNT

    seen: set[str] = set()
    for row in contracts:
        assert isinstance(row["file"], str)
        assert row["file"] not in seen
        seen.add(row["file"])
        assert SHA64_RE.match(row["sha256"])

    soul_root = get_soul_contracts_root()
    soul_pin_raw = (soul_root / SOUL_PIN_REL).read_bytes()
    assert pin["soul_pin_sha256"] == sha256_hex(soul_pin_raw)

    soul_pin = json.loads(soul_pin_raw.decode("utf-8"))
    soul_files = {row["file"] for row in soul_pin["contracts"]}
    assert seen == soul_files


def test_all_44_pinned_files_loadable_and_hashes_match() -> None:
    soul_root = get_soul_contracts_root()
    rows = list_pinned_contracts()
    assert len(rows) == EXPECTED_CONTRACT_COUNT

    for row in rows:
        rel_file = row["file"]
        if rel_file.endswith(".json"):
            parsed = load_contract_json(rel_file, soul_root=soul_root)
            assert isinstance(parsed, dict)
        else:
            text = load_contract_text(rel_file, soul_root=soul_root)
            assert text.strip()


def test_verify_pin_mjs_passes_and_catches_all_three_tamper_vectors(tmp_path: Path) -> None:
    soul_root = get_soul_contracts_root()
    clean_result = _run_verify_pin(PIN_PATH, soul_root)
    assert clean_result.returncode == 0, clean_result.stderr + clean_result.stdout
    assert "verify-pin: PASS — 44/44 files" in clean_result.stdout

    pin_data = load_consumer_pin()
    first_contract = pin_data["contracts"][0]
    first_rel = first_contract["file"]

    # Vector 1: flip 1 byte in a pinned contract file on disk
    tampered_soul = tmp_path / "soul-tampered"
    _copy_soul_checkout(soul_root, tampered_soul)
    target = tampered_soul / first_rel
    original_bytes = target.read_bytes()
    mutated_byte = b" " if original_bytes[-1:] != b" " else b"\t"
    target.write_bytes(original_bytes[:-1] + mutated_byte)
    res_file = _run_verify_pin(PIN_PATH, tampered_soul)
    assert res_file.returncode != 0
    assert "HASH MISMATCH" in (res_file.stderr + res_file.stdout)

    # Vector 2: flip 1 hex character of a sha256 inside contracts-pin.json
    tampered_hash_pin = tmp_path / "pin-bad-hash.json"
    bad_hash_data = json.loads(PIN_PATH.read_text(encoding="utf-8"))
    old_sha = bad_hash_data["contracts"][0]["sha256"]
    bad_hash_data["contracts"][0]["sha256"] = ("0" if old_sha[0] != "0" else "1") + old_sha[1:]
    tampered_hash_pin.write_text(json.dumps(bad_hash_data, indent=2) + "\n", encoding="utf-8")
    res_hash = _run_verify_pin(tampered_hash_pin, soul_root)
    assert res_hash.returncode != 0
    assert "HASH MISMATCH" in (res_hash.stderr + res_hash.stdout)

    # Vector 3: drop 1 entry from contracts[] inside contracts-pin.json
    tampered_drop_pin = tmp_path / "pin-dropped-entry.json"
    dropped_data = json.loads(PIN_PATH.read_text(encoding="utf-8"))
    dropped_data["contracts"] = dropped_data["contracts"][1:]
    tampered_drop_pin.write_text(json.dumps(dropped_data, indent=2) + "\n", encoding="utf-8")
    res_drop = _run_verify_pin(tampered_drop_pin, soul_root)
    assert res_drop.returncode != 0
    assert "MISSING_FROM_CONSUMER_PIN" in (res_drop.stderr + res_drop.stdout)


def test_missing_soul_root_fails_with_zero_skips_when_required(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SAGE_REQUIRE_CONTRACTS", "1")
    monkeypatch.delenv("SOUL_CONTRACTS_ROOT", raising=False)

    with pytest.raises(ContractRootError, match="SOUL_CONTRACTS_ROOT is not set"):
        get_soul_contracts_root()
