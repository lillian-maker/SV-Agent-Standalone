# 全项目体检 · 2026-11-11

对仓库做的一次只读体检：5 个目录批次，115 条发现，全部结论均经命令或读码复核；第一轮只列清单不改码，第二轮按「可直接修」清单逐条修复并合并。

- 分支：audit/health-check-2026-11-10（基于 56f9c07）
- 测试基线：pytest 978 passed / 8 skipped；web lint/typecheck/187 tests/build 全绿；`ruff check tools` 3 个存量错误（唯一红灯）

## 批次与文件

| 批次 | 范围 | 报告 | 条目 | 可直接修 |
|---|---|---|---|---|
| 1 | apps/api | batch1-apps-api.md | 39 | 5 |
| 2 | apps/web | batch2-apps-web.md | 22 | 3 |
| 3 | tools + migrations + infra | batch3-tools-migrations-infra.md | 18 | 3 |
| 4 | sites + outputs + reports | batch4-sites-outputs-reports.md | 17 | 0 |
| 5 | docs + .agents + 根文件 | batch5-docs-agents-root.md | 19 | 0 |
| 合计 | | | 115 | 11 |

## 已修复（PR #1，13 提交，main CI 全绿）

- CI 连红根因（批5 #1）：ci.yml 从未设置 REM_CREDENTIAL_ENCRYPTION_KEY → billing 3 测试 503 → Backend 步骤失败 45+ 次，前端与 e2e 门禁在 CI 从未运行。已加测试专用 Fernet key；e2e 在 CI 首次跑通 5/5。
- e2e 修复包（批2 #2+#3 合并）：3 个锁定流程 spec 补 dialog handler；陈旧断言 FACT SELECTION · 1 改现存文案。
- 10 条直接修复：导入尝试 digest 断言绑定 job.input_digest、删无效果 redis setup、SV-Agent 词表锁定测试、safe_phase_purpose 去重、alembic.ini 占位符、Task Inbox sessionStorage useMemo 化、轮询测试改名+终态用例补齐、ruff check tools 清零、.env.example 可选参数、dev compose 环境块锚点化（渲染逐字节一致）。

## 待审（104 条）

按批次文件内的编号与「需要我审」标记执行。优先建议：

1. worker 三入口不捕获凭据解析异常 → Job 永久卡死（批1 #2）
2. brief 数值 int() 不设防 → 步骤卡 RUNNING 且无法重试（批1 #1）
3. 文档状态头落后实施事实 ×4（批5 #6/#9/#10/#11）
4. scripts 路由裸 RuntimeError、无兜底异常处理器（批1 #3/#4）
5. 其余按批次清单。

## 备注

- 批1 曾报「docs/index.md 悬空引用 reports/*.html」为误报，已撤回（文件在 docs/reports/ 下存在且被跟踪，链接相对 docs/ 解析正确）。
- sites/dist 76MB 媒体（.gitignore 注明 reviewed public static release surface）与 reports/ 3 份日报（活跃 cron 序列）为有意保留，未列为清理项。
- .ua 图谱在体检时落后 HEAD 2 提交；本目录归档后再次落后，需按图谱门禁重扫。
- 本地环境：infra 栈实际端口 55450/56399/5174（tracked compose 的 55432/56379 被本机其他项目占用）；`.claude/worktrees/` 曾有 88MB 残留 worktree，已清理。
