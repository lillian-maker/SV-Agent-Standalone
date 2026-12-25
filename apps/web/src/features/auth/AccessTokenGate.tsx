import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, type FormEvent } from "react";

import {
  clearAccessToken,
  clearBillingAccountId,
  clearUnauthorized,
  getAccessToken,
  getBillingAccountId,
  getUnauthorizedState,
  setAccessToken,
  setBillingAccountId,
  subscribeUnauthorized,
  type UnauthorizedEvent,
} from "./accessGuard";

function failureHeading(event: UnauthorizedEvent): string {
  if (event.status === 426) {
    return event.code === "HOST_VERSION_UNSUPPORTED"
      ? "当前客户端版本过低，请升级后继续"
      : "契约版本不兼容，请升级客户端";
  }
  if (event.status === 403) {
    switch (event.code) {
      case "desktop-token-scope-denied":
        return "当前令牌权限范围不足（403）";
      case "ACCOUNT_MISMATCH":
      case "ACCOUNT_FORBIDDEN":
      case "ACCOUNT_UNAVAILABLE":
        return "计费账户无权访问或不可用（403）";
      case "ROLE_FORBIDDEN":
        return "当前角色无权执行此治理操作（403）";
      case "desktop-account-not-linked":
        return "账号尚未完成绑定，请先通过已验证邮箱登录";
      default:
        return "当前操作被拒绝（403）";
    }
  }
  if (event.code === "desktop-token-revoked") {
    return event.reason === "account_deleted"
      ? "账号已注销，令牌已永久失效"
      : "会话已被吊销，请重新获取令牌";
  }
  if (event.code === "desktop-token-expired") {
    return "访问令牌已过期，请重新获取";
  }
  if (
    event.code === "ACCESS_TOKEN_INVALID" ||
    event.code === "desktop-token-signature-invalid" ||
    event.code === "desktop-token-malformed"
  ) {
    return "访问令牌无效，请重新输入";
  }
  return "需要访问凭据才能继续";
}

export function AccessTokenGate() {
  const queryClient = useQueryClient();
  const [authFailure, setAuthFailure] = useState<UnauthorizedEvent | null>(
    () => getUnauthorizedState(),
  );
  const [draftToken, setDraftToken] = useState<string>(() => getAccessToken());
  const [draftAccountId, setDraftAccountId] = useState<string>(() => getBillingAccountId());

  useEffect(() => {
    return subscribeUnauthorized((next) => {
      setAuthFailure(next);
      if (next) {
        setDraftToken(getAccessToken());
        setDraftAccountId(getBillingAccountId());
      }
    });
  }, []);

  if (!authFailure) return null;

  const showCredentialForm = authFailure.status === 401;

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!draftToken.trim()) return;
    setAccessToken(draftToken);
    if (draftAccountId.trim()) {
      setBillingAccountId(draftAccountId);
    }
    clearUnauthorized();
    void queryClient.invalidateQueries();
  }

  function handleClear() {
    clearAccessToken();
    clearBillingAccountId();
    setDraftToken("");
    setDraftAccountId("");
  }

  return (
    <section
      className="state-card state-error"
      role="alert"
      aria-live="assertive"
      style={{ margin: "16px auto", maxWidth: "1200px" }}
    >
      <strong>{failureHeading(authFailure)}</strong>
      <p>
        {authFailure.status === 426 ? (
          <>服务端要求升级客户端版本（HTTP 426，错误码 <code>{authFailure.code}</code>）。</>
        ) : authFailure.status === 403 ? (
          <>
            当前请求未获授权（HTTP 403，错误码 <code>{authFailure.code}</code>）。已有有效会话令牌已保留，请检查账户选择或联系管理员授权。
          </>
        ) : (
          <>
            服务端已启用 Desktop Bearer 默认拒绝护栏（HTTP 401，错误码 <code>{authFailure.code}</code>
            ）。请输入有效的 Bearer 令牌与计费账户 UUID，凭据仅保存在当前浏览器会话中，不会写入 URL。
          </>
        )}
      </p>
      {showCredentialForm ? (
        <form
          onSubmit={handleSubmit}
          style={{
            display: "flex",
            gap: "8px",
            flexWrap: "wrap",
            alignItems: "center",
            marginTop: "8px",
          }}
        >
          <input
            type="password"
            aria-label="访问凭据"
            value={draftToken}
            onChange={(event) => setDraftToken(event.target.value)}
            placeholder="输入 Bearer 令牌"
            autoComplete="off"
          />
          <input
            type="text"
            aria-label="计费账户 UUID"
            value={draftAccountId}
            onChange={(event) => setDraftAccountId(event.target.value)}
            placeholder="X-Billing-Account UUID（可选）"
            autoComplete="off"
          />
          <button className="button button-primary" type="submit" disabled={!draftToken.trim()}>
            保存并重试
          </button>
          <button className="button button-secondary" type="button" onClick={handleClear}>
            清除凭据
          </button>
        </form>
      ) : (
        <div style={{ marginTop: "8px" }}>
          <button className="button button-secondary" type="button" onClick={() => clearUnauthorized()}>
            关闭提示
          </button>
        </div>
      )}
    </section>
  );
}
