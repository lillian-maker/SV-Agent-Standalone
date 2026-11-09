# 工作台体验审计 2026-11-09

- [x] Read the Principles section of the poteto-mode skill.
- [x] Phase A: Frame.
- [ ] Phase B: Design the workflow.
- [ ] Phase C: Run the loop.
- [ ] Phase D: Keep the audit trail.
- [ ] Phase E: Verify and hand back.

## Done predicate

粉红台与 SV-Agent 的公开路由、可发现详情页、桌面/390px 手机状态均有本次浏览器观察。每条问题带复现、严重程度、六维分类与验收条件；阻断导航或会产生错误用户认知的 P0/P1 在本地通过子 Agent 修复、回归测试和真实浏览器验证。未验证能力与生产部署不声明完成。

## Scope and safety

以真实路由清单决定页数。主会话负责生产浏览器只读走查；一个只读 Agent 负责本仓源码与测试的状态/交互覆盖审查。修复 Agent 仅获互不重叠文件范围。main 分支，不创建 worktree。不触发付费 provider、不写生产记录、不删除、不部署、不提交、不推送。截图及原始观察在仓外临时目录。

## Units

- [ ] Frame / source inventory and runtime ownership.
- [ ] Fan out / independent source review of public route interactions.
- [ ] Aggregate / desktop and mobile browser observations, keyboard, error, navigation and recovery.
- [ ] Report / prioritize by user impact and six dimensions.
- [ ] Delegate confirmed high-priority fixes with test-first contract.
- [ ] Run local unit/style/type/build gates and browser regression.
- [ ] Write durable prioritized UX report and regenerate graph using supported repository workflow.

## Throughput checkpoint

首轮仅一个源码审查 Agent，主会话先扫共享 Shell，再沿创建/执行/复核主流程。浏览器遇到重复共享缺陷只记录一次；深层资源缺失用安全的只读错误态，不制造生产 fixture。预计两组修复以内，超出范围列为有验收条件的下一批，不把无限审计伪装为完成。

## Principles applied

Experience First 使优先级按任务阻断和认知负担排序，不按装饰数量排序。Prove It Works 使 HTTP 200 与页数统计不再被当作完整交互验收。

## Decision trail

- 2026-11-09 起始 git status 为 clean main。旧 13 页记录只覆盖正常桌面页面，不证明手机导航、错误恢复、持久化或全部交互。
- graph MCP 工具本会话不可用，ToolSearch 未找到对应工具。使用现有 .ua 路由索引及直接源码/运行证据，不声称已用 graph MCP。
