import { useEffect, useState } from "react";

import { api, apiUrl } from "../../api/client";

type TicketState = {
  key: string;
  status: "ready" | "error";
};

export function AuthorizedVideo({ path }: { path: string }) {
  const [attempt, setAttempt] = useState(0);
  const [state, setState] = useState<TicketState | null>(null);
  const requestKey = `${path}#${attempt}`;

  useEffect(() => {
    let active = true;
    api
      .issueResourceTicket(path)
      .then(() => {
        if (active) setState({ key: requestKey, status: "ready" });
      })
      .catch(() => {
        if (active) setState({ key: requestKey, status: "error" });
      });
    return () => {
      active = false;
    };
  }, [path, requestKey]);

  const currentStatus = state?.key === requestKey ? state.status : "loading";

  if (currentStatus === "error") {
    return (
      <div className="inline-error" role="alert">
        <span>媒体访问票据获取失败，请确认访问凭据有效后重试。</span>{" "}
        <button
          className="button button-secondary"
          type="button"
          onClick={() => setAttempt((value) => value + 1)}
        >
          重试加载视频
        </button>
      </div>
    );
  }

  if (currentStatus === "loading") {
    return <p className="muted">正在准备成片预览…</p>;
  }

  return <video controls src={apiUrl(path)} />;
}
