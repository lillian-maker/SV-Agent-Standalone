"""Architecture tests: every paid external call path is ledger-guarded & Wave-4 locked."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from app.api.auth import validate_startup_security
from app.domain.billing.ledger import assert_live_charge_disabled_or_approved
from app.domain.billing.price_card import LiveChargeLockedError
from app.settings import Settings

REPO_ROOT = Path(__file__).resolve().parents[5]
APP_ROOT = REPO_ROOT / "apps" / "api" / "app"

# Explicit allowlist of files permitted to invoke provider .generate() / .submit() / .synthesize()
# directly (either guarded orchestrators or internal provider wrappers/adapters).
ALLOWED_PAID_CALL_FILES: frozenset[str] = frozenset(
    {
        "apps/api/app/application/video_project_executor.py",
        "apps/api/app/application/video_shot_executor.py",
        "apps/api/app/application/viral_replication_executor.py",
        "apps/api/app/application/multilingual_dubbing.py",
        "apps/api/app/application/video_poll_service.py",
        "apps/api/app/application/script_ledger_provider.py",
        "apps/api/app/application/generations.py",
        "apps/api/app/adapters/providers/fallback.py",
        "apps/api/app/adapters/providers/fallback_text.py",
        "apps/api/app/adapters/providers/fallback_video.py",
        "apps/api/app/adapters/providers/tencent_vod_aigc_image.py",
        "apps/api/app/adapters/providers/tencent_mps_tts.py",
        "apps/api/app/adapters/providers/tokenhub_video.py",
        "apps/api/app/adapters/providers/tokenhub_text.py",
        "apps/api/app/adapters/providers/openai_compatible.py",
        "apps/api/app/adapters/providers/deterministic.py",
        "apps/api/app/worker/tasks.py",
    }
)


def _provider_calls_in_file(path: Path) -> list[tuple[int, str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    hits: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        method = node.func.attr
        if method not in {"generate", "synthesize", "submit"}:
            continue
        receiver = ast.unparse(node.func.value)
        if any(
            key in receiver
            for key in (
                "provider",
                "text_provider",
                "image_provider",
                "image_task_provider",
                "video_provider",
                "tts_provider",
                "script_provider",
            )
        ):
            hits.append((node.lineno, f"{receiver}.{method}()"))
    return hits


def test_all_external_provider_calls_stay_within_ledger_guarded_allowlist() -> None:
    violations: list[str] = []
    for py_path in sorted(APP_ROOT.rglob("*.py")):
        rel = py_path.relative_to(REPO_ROOT).as_posix()
        hits = _provider_calls_in_file(py_path)
        if hits and rel not in ALLOWED_PAID_CALL_FILES:
            for lineno, expr in hits:
                violations.append(f"{rel}:{lineno}: {expr}")
    assert not violations, f"Unlisted paid provider call paths found: {violations}"


def test_executor_text_and_sync_image_paths_reserve_before_calling_provider() -> None:
    executor_src = (APP_ROOT / "application" / "video_project_executor.py").read_text(
        encoding="utf-8"
    )
    assert "reserve_text_submit" in executor_src
    assert "reserve_image_submit" in executor_src
    assert "self._check_budget(\n                project,\n                images=count,\n                submit=False" not in executor_src

    tasks_src = (APP_ROOT / "worker" / "tasks.py").read_text(encoding="utf-8")
    assert "LedgerGuardedScriptProvider" in tasks_src


def test_shot_executor_paid_calls_reserve_and_guard_before_provider() -> None:
    executor_src = (APP_ROOT / "application" / "video_project_executor.py").read_text(
        encoding="utf-8"
    )
    assert "invoke_guarded_tts_synthesize" not in executor_src

    shot_path = APP_ROOT / "application" / "video_shot_executor.py"
    shot_src = shot_path.read_text(encoding="utf-8")
    assert "invoke_guarded_tts_synthesize" not in shot_src

    tree = ast.parse(shot_src, filename=str(shot_path))
    checked_methods = 0
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        provider_lines: list[int] = []
        reserve_lines: list[int] = []
        guard_lines: list[int] = []
        for child in ast.walk(node):
            if not isinstance(child, ast.Call):
                continue
            if isinstance(child.func, ast.Attribute):
                attr = child.func.attr
                recv = ast.unparse(child.func.value)
                if (
                    attr in {"submit", "synthesize", "generate"}
                    and any(k in recv for k in ("provider", "service"))
                    and (attr == "submit" or "provider" in recv)
                ):
                    provider_lines.append(child.lineno)
                if attr.startswith("reserve_") and attr.endswith("_submit"):
                    reserve_lines.append(child.lineno)
            elif isinstance(child.func, ast.Name) and child.func.id == "ensure_paid_calls_enabled":
                guard_lines.append(child.lineno)
        if not provider_lines:
            continue
        checked_methods += 1
        first_call = min(provider_lines)
        assert reserve_lines and min(reserve_lines) < first_call, (
            f"{node.name}: paid call at line {first_call} lacks prior reserve_*_submit"
        )
        assert guard_lines and min(guard_lines) < first_call, (
            f"{node.name}: paid call at line {first_call} lacks prior ensure_paid_calls_enabled"
        )
    assert checked_methods >= 2


def test_viral_replication_executor_reserves_and_guards_before_provider() -> None:
    vr_path = APP_ROOT / "application" / "viral_replication_executor.py"
    tree = ast.parse(vr_path.read_text(encoding="utf-8"), filename=str(vr_path))
    decomp_fn = next(
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.AsyncFunctionDef) and n.name == "execute_decompose"
    )
    provider_lines: list[int] = []
    reserve_lines: list[int] = []
    guard_lines: list[int] = []
    for child in ast.walk(decomp_fn):
        if not isinstance(child, ast.Call):
            continue
        if isinstance(child.func, ast.Attribute):
            if child.func.attr in {"transcribe", "analyze"}:
                provider_lines.append(child.lineno)
            if child.func.attr == "reserve_viral_replication_stage":
                reserve_lines.append(child.lineno)
        elif isinstance(child.func, ast.Name) and child.func.id == "ensure_paid_calls_enabled":
            guard_lines.append(child.lineno)
    assert provider_lines, "Expected ASR/visual calls in execute_decompose"
    first_call = min(provider_lines)
    assert guard_lines and min(guard_lines) < first_call
    assert reserve_lines and min(reserve_lines) < first_call


def test_wave4_live_charge_lock_defaults_false_and_fails_closed() -> None:
    cfg = Settings(_env_file=None)  # type: ignore[call-arg]
    assert cfg.store_workflow_live_charge_enabled is False

    env_example = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    assert "REM_STORE_WORKFLOW_LIVE_CHARGE_ENABLED=false" in env_example

    prod_compose = (REPO_ROOT / "infra" / "docker-compose.prod.yml").read_text(
        encoding="utf-8"
    )
    assert "REM_STORE_WORKFLOW_LIVE_CHARGE_ENABLED: ${REM_STORE_WORKFLOW_LIVE_CHARGE_ENABLED:-false}" in prod_compose

    # Direct guard refuses live charge without approved adapter.
    with pytest.raises(LiveChargeLockedError) as exc:
        assert_live_charge_disabled_or_approved(
            live_charge_enabled=True, live_adapter_registered=False
        )
    assert exc.value.code == "LIVE_CHARGE_LOCKED"

    # Startup validation rejects live charge enabled in any environment.
    locked_cfg = Settings(
        _env_file=None,  # type: ignore[call-arg]
        store_workflow_live_charge_enabled=True,
    )
    with pytest.raises(RuntimeError, match="REM_STORE_WORKFLOW_LIVE_CHARGE_ENABLED"):
        validate_startup_security(locked_cfg)


def test_reserve_sell_guards_included_ops_with_project_lock_and_cumulative_cap() -> None:
    """W3-FIX1: included sell reserves serialize on video_projects row lock and enforce cumulative cap."""
    ledger_src = (APP_ROOT / "application" / "points_ledger.py").read_text(encoding="utf-8")
    tree = ast.parse(ledger_src, filename="points_ledger.py")
    reserve_sell_fn = next(
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.AsyncFunctionDef) and n.name == "reserve_sell"
    )
    called_attrs = {
        node.func.attr
        for node in ast.walk(reserve_sell_fn)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }
    assert "lock_video_project" in called_attrs
    assert "get_project_included_cost_cny" in called_attrs
    assert "assert_included_cost_within_cap" in called_attrs
    assert "assert_cost_within_cap" in called_attrs


def test_multilingual_dubbing_reserves_and_guards_before_translation_provider() -> None:
    """B9: translation calls must be preceded by ensure_paid_calls_enabled and reserve_sell."""
    md_path = APP_ROOT / "application" / "multilingual_dubbing.py"
    tree = ast.parse(md_path.read_text(encoding="utf-8"), filename=str(md_path))
    fn = next(
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.AsyncFunctionDef) and n.name == "generate_fact_translations"
    )
    provider_lines: list[int] = []
    reserve_lines: list[int] = []
    guard_lines: list[int] = []
    for child in ast.walk(fn):
        if not isinstance(child, ast.Call):
            continue
        if isinstance(child.func, ast.Attribute):
            if child.func.attr == "translate":
                provider_lines.append(child.lineno)
            if child.func.attr == "reserve_sell":
                reserve_lines.append(child.lineno)
        elif isinstance(child.func, ast.Name) and child.func.id == "ensure_paid_calls_enabled":
            guard_lines.append(child.lineno)
    assert provider_lines, "Expected translation_provider.translate call"
    first_call = min(provider_lines)
    assert guard_lines and min(guard_lines) < first_call
    assert reserve_lines and min(reserve_lines) < first_call
