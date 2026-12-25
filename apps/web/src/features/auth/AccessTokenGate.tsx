import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, type FormEvent } from "react";

import {
  clearAccessToken,
  clearUnauthorized,
  getAccessToken,
  getUnauthorizedState,
  setAccessToken,
  subscribeUnauthorized,
  type UnauthorizedEvent,
} from "./accessGuard";

export function AccessTokenGate() {
  const queryClient = useQueryClient();
  const [unauthorized, setUnauthorized] = useState<UnauthorizedEvent | null>(
    () => getUnauthorizedState(),
  );
  const [draftToken, setDraftToken] = useState<string>(() => getAccessToken());

  useEffect(() => {
    return subscribeUnauthorized((next) => {
      setUnauthorized(next);
      if (next) {
        setDraftToken(getAccessToken());
      }
    });
  }, []);

  if (!unauthorized) return null;

  const isInvalid = unauthorized.code === "ACCESS_TOKEN_INVALID";

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!draftToken.trim()) return;
    setAccessToken(draftToken);
    clearUnauthorized();
    void queryClient.invalidateQueries();
  }

  function handleClear() {
    clearAccessToken();
    setDraftToken("");
  }

  return (
    <section
      className="state-card state-error"
      role="alert"
      aria-live="assertive"
      style={{ margin: "16px auto", maxWidth: "1200px" }}
    >
      <strong>{isInvalid ? "访问凭据无效，请重新输入" : "需要访问凭据才能继续"}</strong>
      <p>
        服务端已启用默认拒绝访问护栏（HTTP 401）。请输入有效的访问凭据（
        <code>X-Access-Token</code>），凭据仅保存在当前浏览器会话中。
      </p>
      <form
        onSubmit={handleSubmit}
        style={{ display: "flex", gap: "8px", flexWrap: "wrap", alignItems: "center", marginTop: "8px" }}
      >
        <input
          type="password"
          aria-label="访问凭据"
          value={draftToken}
          onChange={(event) => setDraftToken(event.target.value)}
          placeholder="输入访问凭据"
          autoComplete="off"
        />
        <button className="button button-primary" type="submit" disabled={!draftToken.trim()}>
          保存并重试
        </button>
        <button className="button button-secondary" type="button" onClick={handleClear}>
          清除凭据
        </button>
      </form>
    </section>
  );
}
