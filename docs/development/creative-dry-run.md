# Creative Dry-Run Exporter (`tools/creative_dry_run.py`)

`tools/creative_dry_run.py` 是 Q2 小额实拍开闸前的**零付费干跑彩排工具**（W6-I4）。它仅调用已合入仓库的 W6-I1 / W6-I2 / W6-I3 领域函数与合成价目卡，不重写业务逻辑，不联网，不修改业务代码。

## 安全与红线边界

- **三层零出站**：运行期间自动挂载 `ZeroEgressGuard`，阻断 `socket`、`httpx`、`aiohttp` 与 `urllib` 出站请求，报告末尾固定输出 `出站请求数：0`。
- **禁止写入仓库**：`--out` 指向仓库目录内（含符号链接逃逸）时会立即报错退出且不创建目录。
- **不复制商业媒体进仓库**：`tools/creative_dry_run_fixtures/` 仅包含 Momcozy 商品元数据与脚本 JSON（均注明“仅内部质量实验，不对外发布投放”）。真实参考图目录仅通过 `--image-dir` 只读引用。
- **绝不代签商品图**：净化后的图片均导出至 `<out>/cleaned_images/`，且未人工签认时一律标记 `IMAGE_CLAIM_ATTESTATION_REQUIRED`；信息图一律标记 `REJECT_INFOGRAPHIC` / `IMAGE_CONTAINS_UNCONFIRMED_CLAIM`。

## 常用命令

```bash
uv run --project apps/api python tools/creative_dry_run.py \
  --script tools/creative_dry_run_fixtures/momcozy_kleanpal_pro_script.json \
  --facts tools/creative_dry_run_fixtures/momcozy_kleanpal_pro_facts.json \
  --image-dir /path/to/readonly/kleanpal-refs \
  --models kling-video-v4,minimax-video-h3,pixverse-video-c1 \
  --tier standard \
  --out /path/outside/repo/kleanpal-pro-standard
```

参数说明：

| 参数 | 说明 |
| --- | --- |
| `--script` | 逐镜脚本 JSON（含 `voiceover_segments`、`duration`、`execution_class`、`visual`、`action`、`camera`） |
| `--facts` | 商品元数据与 `confirmed_facts` / `excluded_facts` JSON |
| `--image-dir` | 可选，只读参考图目录（支持 `.png` / `.jpg` / `.jpeg` 与可选 `hygiene_manifest.json`；JPEG 通过跨平台 `ffmpeg` 转 PNG，无 macOS `sips` 依赖） |
| `--models` | 逗号分隔模型列表，默认 `kling-video-v4,minimax-video-h3,pixverse-video-c1` |
| `--tier` | `standard` 或 `hd` |
| `--price-card-version` | 价目卡版本，默认 `synthetic-2026-12-v1`（报告自动附带另一版本对照） |
| `--out` | 导出目录（必须在仓库外） |

## 导出产物

- `report.md`：负责人评审用可读报告（脚本/语速校验、合规报告与 4 条必拦探针、6 类镜头路由表、三模型提示词与载荷快照、图片净化对比含 `填充色`（支持 `pad_rgb: "auto"` 自动取裁剪后四边像素通道中位数）/ `seamless_extension` / `pad_ratio` / `可作首帧？`、ASS 参数、费用预估与 ¥45 封顶判定、出站请求数）。
- `report.json`：机器可读完整导出数据。
- `subtitles.ass`：TikTok 风格 ASS 字幕（已校验剥离标签后通过 `fact_gate`）。
- `cleaned_images/`：传入 `--image-dir` 时导出的确定性净化 9:16 PNG 图（信息图不导出）。

## 单元测试

```bash
uv run --project apps/api python -m pytest apps/api/tests/unit/tools/test_creative_dry_run.py -q
```
