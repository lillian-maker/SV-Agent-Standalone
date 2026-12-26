import { useState } from "react";

import { exportDiagnosticBundle } from "../api/diagnostics";
import { ApiProblem } from "../api/http";

export function DiagnosticBundleSection() {
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const handleExport = async () => {
    setBusy(true);
    setNotice(null);
    setError(null);
    try {
      const { blob, filename } = await exportDiagnosticBundle();
      const objectUrl = URL.createObjectURL(blob);
      try {
        const anchor = document.createElement("a");
        anchor.href = objectUrl;
        anchor.download = filename;
        document.body.appendChild(anchor);
        anchor.click();
        anchor.remove();
      } finally {
        URL.revokeObjectURL(objectUrl);
      }
      setNotice("脱敏诊断包已下载到本地。");
    } catch (err) {
      if (err instanceof ApiProblem && err.problem.status === 403) {
        setError("仅工作区治理角色（owner / billing_admin）可导出诊断包。");
      } else if (err instanceof ApiProblem) {
        setError(err.problem.detail);
      } else {
        setError("诊断包导出失败，请稍后重试。");
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="diagnostic-bundle-section" aria-labelledby="diagnostic-bundle-heading">
      <div className="page-heading">
        <div>
          <h2 id="diagnostic-bundle-heading">本地脱敏诊断包</h2>
          <p>
            仅在您主动点击时生成并下载到本地 ZIP；不包含业务内容、密钥、令牌、预签名参数或外部遥测上报。
          </p>
        </div>
        <button
          type="button"
          className="button button-secondary"
          onClick={() => void handleExport()}
          disabled={busy}
        >
          {busy ? "正在生成…" : "导出脱敏诊断包（ZIP）"}
        </button>
      </div>
      {notice && (
        <p className="provider-notice" role="status">
          {notice}
        </p>
      )}
      {error && (
        <p className="provider-error" role="alert">
          {error}
        </p>
      )}
    </section>
  );
}
