# Oumomo Clean-Room Experiment Tools

本目录承载净室实验的契约校验、受控退化夹具生成与媒体探针工具（非托管 CI 门禁）。

## 测试分区（`SUP-012` / `DEC-M3-10`）

- **`tests/`（公开稀疏检出可运行）**：覆盖 `contracts.py`、`media_probe.py`、`create_degradations.py`（`test_generates_six_hashed_controlled_variants` 在宿主机缺 `ffmpeg` 时跳过）：
  ```bash
  uv run --project apps/api python -m unittest discover -s tools/oumomo_experiments/tests -v
  ```
- **`private_tests/`（仅在包含 `outputs/` 的完整本地检出中运行）**：`test_skill_evidence_validator.py` 依赖 `outputs/oumomo-reverse-engineering/skills/oumomo-clean-room-experiment-runner/scripts/validate_evidence.py`，遵循 `DEC-M3-05` 显式隔离，避免稀疏检出产生误报失败：
  ```bash
  uv run --project apps/api python -m unittest discover -s tools/oumomo_experiments/private_tests -v
  ```

## 可选：人工迁回 `validate_evidence.py`

如后续负责人决定在稀疏检出下也直接运行证据校验脚本单测，可在完整克隆中人工执行：

```bash
git mv outputs/oumomo-reverse-engineering/skills/oumomo-clean-room-experiment-runner/scripts/validate_evidence.py \
       tools/oumomo_experiments/validate_evidence.py
```

随后同步更新 `private_tests/test_skill_evidence_validator.py` 的 `SCRIPT` 路径并移回 `tests/`。
