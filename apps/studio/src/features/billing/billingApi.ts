import { request } from "../../api/http";
import type {
  CreditsBalanceOutput,
  CreditsLedgerOutput,
  CreditsProjectsUsageOutput,
  RequestOptions,
} from "../../api/types";

export interface ProjectsUsageParams {
  cursor?: string;
  limit?: number;
  month?: string;
}

export interface LedgerQueryParams {
  cursor?: string;
  limit?: number;
  project_id?: string;
  entry_type?: "reserve" | "settle" | "release";
}

export const billingApi = {
  getBalance: (options?: RequestOptions) =>
    request<CreditsBalanceOutput>("/api/v1/credits/balance", { signal: options?.signal }),
  getProjectsUsage: (params: ProjectsUsageParams = {}, options?: RequestOptions) => {
    const query = new URLSearchParams();
    if (params.cursor) query.set("cursor", params.cursor);
    if (params.limit != null) query.set("limit", String(params.limit));
    if (params.month) query.set("month", params.month);
    const suffix = query.toString();
    return request<CreditsProjectsUsageOutput>(
      `/api/v1/credits/projects-usage${suffix ? `?${suffix}` : ""}`,
      { signal: options?.signal },
    );
  },
  getLedger: (params: LedgerQueryParams = {}, options?: RequestOptions) => {
    const query = new URLSearchParams();
    if (params.cursor) query.set("cursor", params.cursor);
    if (params.limit != null) query.set("limit", String(params.limit));
    if (params.project_id) query.set("project_id", params.project_id);
    if (params.entry_type) query.set("entry_type", params.entry_type);
    const suffix = query.toString();
    return request<CreditsLedgerOutput>(
      `/api/v1/credits/ledger${suffix ? `?${suffix}` : ""}`,
      { signal: options?.signal },
    );
  },
};
