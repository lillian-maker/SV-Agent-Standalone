# 开发机 Fake-IP DNS 与 `SsrfGuard` 拦截说明

> 更新：W5-FIX7（2027-01-01）· 相关代码：`apps/api/app/adapters/connectors/ssrf.py`、`apps/api/app/adapters/providers/tencent_mps_tts.py`、`apps/api/app/application/video_project_executor.py`

## 现象

在开启本地代理软件 Fake-IP DNS 模式的开发机上，出现以下拦截属于同一根因：

- 下载腾讯云 VOD AIGC 临时图片或 MPS 音频时，被 `SsrfGuard` 拒绝，报错信息为 `Target resolves to a non-public address`（错误码 `SOURCE_FETCH_BLOCKED`）。
- 运行依赖真实公网域名解析的后端测试（例如 `test_two_tenant_full_resource_isolation_and_no_existence_oracle`）时，请求 `https://example.com/...` 返回 `422 SOURCE_FETCH_BLOCKED`。

## 原因

代理软件的 Fake-IP DNS 会把公网域名解析为保留/非公网网段（常见为 RFC 2544 基准测试网段 `198.18.0.0/15`，也可能是 CGNAT `100.64.0.0/10` 或其他私网地址）。

`SsrfGuard`（`apps/api/app/adapters/connectors/ssrf.py`）通过 `_assert_public_ip` 与 `_BLOCKED_NETWORKS` 对解析结果执行严格校验，拒绝一切非公网 IP（含私网、回环、链路本地、保留与基准测试网段）。该拦截是预期中的安全行为。

## 安全边界（严禁事项）

- **不得放宽 `SsrfGuard`**，不得移除或跳过 `_assert_public_ip` 校验。
- **不得将 `198.18.0.0/15` 或任何非公网网段加入白名单**。
- **不得新增按域名或环境变量绕过 SSRF 校验的开关**。

## 开发机处理办法

任选以下一种方式使目标域名解析为真实公网 IP：

1. **为容器显式指定公共 DNS（推荐）**：
   - 使用 `docker run` 时添加 `--dns 223.5.5.5 --dns 119.29.29.29`（或团队认可的其他公共递归 DNS）。
   - 使用 `docker compose` 本地临时 override 时，在对应服务下添加：
     ```yaml
     dns:
       - 223.5.5.5
       - 119.29.29.29
     ```
2. **关闭代理客户端的 Fake-IP DNS 模式**：
   - 在本机代理配置中将 DNS 模式切换为真实 IP 解析（例如 `redir-host`），或暂时关闭 TUN/Fake-IP 接管后再运行媒体下载与验证脚本。
3. **在代理规则中将相关域名加入 `fake-ip-filter`**：
   - 将腾讯云临时媒体域名（如 `*.myqcloud.com`、`*.vod2.myqcloud.com`、`*.vod.tencentcloudapi.com`）以及测试域名（`example.com`）加入代理客户端的 `fake-ip-filter`，使其返回真实公网 IP。

## 生产环境说明

生产服务器与容器运行时直接通过云厂商标准递归 DNS 解析公网域名，不存在开发机桌面代理的 Fake-IP DNS 劫持，因此 **生产环境不受影响**。
