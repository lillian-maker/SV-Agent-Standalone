# ADR 0025：新网页前端 `apps/studio` 与单一设计令牌系统（AD-8）

- 状态：`Proposed`（W0-2 草案，待 F1 实施后更新为 `Accepted`）
- 日期：2026-12-27
- 会话与归属：W0-2（草案）→ F1（骨架与设计系统）、F2a/F2b/F3（业务页面）
- 关联决策：[ADR 0018](0018-web-session-auth-and-csrf.md)、[ADR 0019](0019-dual-surface-routing-and-mcp-origin-isolation.md)、[ADR 0021](0021-studio-api-sse-events-cancel-and-direct-upload.md)

## 背景

现状核实（W0-1 `verification-ledger.md` G8）确认：现有 `apps/web` 共 3.1 万行代码，定位是“桌面令牌调试台 + 内部运营台”——依赖手工粘贴 Bearer 令牌、把请求改写到 `/api/desktop/v1`、含 24 处原生 `<select>`、无设计系统组件库、无国际化、三个主页面高达 891–1637 行，且采用临时中性基线令牌而非正式产品视觉体系。直接在 `apps/web` 上改造成卖家端相当于边拆房边住人。

## 决定

1. **新建独立产品前端 `apps/studio`**：与冻结的内部运营台 `apps/web`（迁至 `/ops/`）物理分离；不属于重复门面（已按协议 §2 授权）。
2. **技术栈与工具链锁定（修正 `F1-1`）**：
   - 运行时与构建锁定 **Node 22.x**（避免宿主机 Node 26 与容器原生依赖混装）；
   - 框架/路由/查询/类型/检查沿用 `apps/web` 既有版本：**React 19.2.8、Vite 8.4.6、Vitest 4.1.12、TypeScript 6.0.3、ESLint 10.17.0、TanStack Query、react-router**；
   - 样式与组件对齐 `sage-homepage-next`：**Tailwind CSS 4.1.18、shadcn/ui（源码拷贝模式）、lucide-react、cva、clsx、tailwind-merge、Radix 基础原语**；不引入状态管理库、CSS-in-JS 或第二套组件库。
3. **规范闸门与单一设计令牌文件**：`DESIGN_SPEC_PATH` 为前端会话硬前置（除获批 `SKELETON_ONLY=1` 外）。F0 从设计规范抽取令牌清单，F1 在 `apps/studio/src/styles/` 下生成唯一令牌文件；配置自动 lint 守卫拦截令牌文件外的硬编码颜色、任意值尺寸类名与内联视觉数值。
4. **数据层复制改造（严禁碰 `apps/web`）**：从 `apps/web` **复制**错误解析、各资源 API、可见性轮询、票据式媒体播放、幂等恢复与包体预算脚本后改造为同源 `/api/v1` 纯 Cookie + `X-CSRF-Token` 请求层（无 `Authorization` 头、无桌面版本头伪装、无浏览器存储令牌、禁调 `/mcp/v1`），并封装基于 PostgreSQL `Last-Event-ID` 的 SSE 续传钩子。
5. **契约与类型单源**：扩充 `tools/ci/generate_openapi_types` 同时生成并校验 `apps/web` 与 `apps/studio` 的 TypeScript 声明；开发/测试默认直接读取仓内 `docs/product/studio/mocks/`，不另抄副本。
6. **国际化与无障碍**：内置中英文双语资源与硬编码可见文字 lint 守卫；所有交互组件满足键盘操作与 WCAG 2.2 AA 基线。

## 比较过的方案

- **方案 A：在 `apps/web` 原地改造为卖家端**：重构破坏内部运营/对账/BYOK 工具，且与正在进行的后端并行会话互相干扰，否决。
- **方案 B：引入微前端框架同时运行两套 UI**：无必要增加首屏包体与部署复杂度，否决。
- **方案 C（采用）：新建 `apps/studio` + 复制并改造纯 Cookie 数据层 + 冻结 `apps/web` 为 `/ops/` 运营台**。

## 后果

- F1 需在 `pr-quick` 与 `main-full` 接入 `apps/studio` 门禁（遵守 `test_ci_workflow_hygiene.py`）。
- F2a、F2b、F3 可在 F1 完成后按功能目录三路并行开发。
- `apps/web` 零业务改动，仅由 B5 迁至 `/ops/`。

## 回滚方式

反向代理将 `/` 切回静态占位页或维护页，并从 CI 移除 `apps/studio` 步骤即可；`apps/web` 与后端 `/api/desktop/v1` 全程未受影响。
