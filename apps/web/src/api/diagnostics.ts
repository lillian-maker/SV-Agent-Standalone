import { getAuthHeaders, notifyAuthFailure } from "../features/auth/accessGuard";
import { ApiProblem, desktopApiUrl } from "./http";
import type { ProblemDetails } from "./types";

export interface DiagnosticBundleDownload {
  blob: Blob;
  filename: string;
}

function parseFilename(disposition: string | null): string {
  if (!disposition) return "diagnostic-bundle.zip";
  const match = disposition.match(/filename="?([^";]+)"?/i);
  return match && match[1] ? match[1] : "diagnostic-bundle.zip";
}

/**
 * Explicitly trigger a local, redacted diagnostic bundle ZIP export (D-83).
 * Never runs automatically; never sends data to any external telemetry host.
 */
export async function exportDiagnosticBundle(): Promise<DiagnosticBundleDownload> {
  const response = await fetch(desktopApiUrl("/api/v1/diagnostics/bundle"), {
    method: "POST",
    headers: {
      ...getAuthHeaders(),
    },
  });

  if (!response.ok) {
    let code = "DIAGNOSTIC_BUNDLE_FAILED";
    let title = "诊断包导出失败";
    let detail = `导出失败（HTTP ${response.status}）。`;
    let reason: string | undefined;
    try {
      const data = (await response.json()) as Record<string, unknown>;
      const errorObj =
        data.error && typeof data.error === "object"
          ? (data.error as Record<string, unknown>)
          : null;
      if (errorObj && typeof errorObj.code === "string") code = errorObj.code;
      else if (typeof data.code === "string") code = data.code;
      if (errorObj && typeof errorObj.message === "string") detail = errorObj.message;
      else if (typeof data.detail === "string") detail = data.detail;
      if (typeof data.title === "string") title = data.title;
      if (errorObj && typeof errorObj.reason_code === "string") reason = errorObj.reason_code;
    } catch {
      // Keep safe HTTP status fallback when response is not JSON.
    }
    const problem: ProblemDetails = {
      type: "about:blank",
      title,
      status: response.status,
      detail,
      code,
      reason,
      request_id: response.headers.get("X-Request-Id") ?? "",
    };
    if (response.status === 401) {
      notifyAuthFailure({ status: 401, code, detail, reason });
    }
    throw new ApiProblem(problem);
  }

  return {
    blob: await response.blob(),
    filename: parseFilename(response.headers.get("Content-Disposition")),
  };
}
