"""Unit tests for newly authored infra/ops/ backup and reconcile scripts (DEC-M3-04)."""

from __future__ import annotations

import importlib.util
import sys
from datetime import UTC, datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
OPS_DIR = REPO_ROOT / "infra" / "ops"


def _load_module(name: str, path: Path) -> object:
    if str(OPS_DIR) not in sys.path:
        sys.path.insert(0, str(OPS_DIR))
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_backup_cos_signing_and_retention_logic(tmp_path: Path) -> None:
    backup = _load_module("backup_databases_to_cos", OPS_DIR / "backup_databases_to_cos.py")

    headers = backup.sign_cos_request(  # type: ignore[attr-defined]
        method="GET",
        host="bucket.cos.ap-singapore.myqcloud.com",
        uri_path="/",
        secret_id="ak-test",
        secret_key="sk-test",
        query_params={"prefix": "backups/sv-agent/", "max-keys": "1000"},
        extra_headers={"Content-MD5": "dGVzdA=="},
        now=1700000000,
    )
    auth = headers["Authorization"]
    assert "q-url-param-list=max-keys;prefix" in auth
    assert "q-header-list=content-md5;host" in auth
    assert "q-signature=" in auth

    keys = [
        "backups/sv-agent/20261101/a.dump",
        "backups/sv-agent/20261220/b.dump",
        "backups/sv-agent/20261225/c.dump",
    ]
    expired = backup.select_expired_keys(  # type: ignore[attr-defined]
        keys,
        retain_days=30,
        now=datetime(2026, 12, 26, tzinfo=UTC),
    )
    assert expired == ["backups/sv-agent/20261101/a.dump"]

    old_dir = tmp_path / "sv-agent" / "20261101"
    fresh_dir = tmp_path / "sv-agent" / "20261225"
    old_dir.mkdir(parents=True)
    fresh_dir.mkdir(parents=True)
    pruned = backup.prune_local_backups(  # type: ignore[attr-defined]
        tmp_path / "sv-agent",
        retain_days=30,
        now=datetime(2026, 12, 26, tzinfo=UTC),
    )
    assert pruned == ["20261101"]
    assert not old_dir.exists()
    assert fresh_dir.exists()


def test_reconcile_storage_detects_drift_and_repairs_on_apply(tmp_path: Path) -> None:
    reconcile = _load_module("reconcile_storage", OPS_DIR / "reconcile_storage.py")

    local_dir = tmp_path / "local"
    remote_dir = tmp_path / "remote"
    (local_dir / "clips").mkdir(parents=True)
    (remote_dir / "clips").mkdir(parents=True)

    (local_dir / "clips" / "a.mp4").write_bytes(b"video-a")
    (local_dir / "clips" / "b.mp4").write_bytes(b"video-b-new")
    (remote_dir / "clips" / "b.mp4").write_bytes(b"video-b-old")

    dry = reconcile.reconcile_local_dirs(local_dir, remote_dir, apply=False)  # type: ignore[attr-defined]
    assert dry["status"] == "RECONCILE_DRIFT"
    assert dry["missing_remote"] == ["clips/a.mp4"]
    assert dry["hash_mismatch"] == ["clips/b.mp4"]
    assert not (remote_dir / "clips" / "a.mp4").exists()

    applied = reconcile.reconcile_local_dirs(local_dir, remote_dir, apply=True)  # type: ignore[attr-defined]
    assert applied["status"] == "RECONCILE_CLEAN"
    assert sorted(applied["repaired"]) == ["clips/a.mp4", "clips/b.mp4"]

    after = reconcile.reconcile_local_dirs(local_dir, remote_dir, apply=False)  # type: ignore[attr-defined]
    assert after["status"] == "RECONCILE_CLEAN"
