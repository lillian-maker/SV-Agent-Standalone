import { encodePathSegment, request } from "./http";
import type {
  BillingSummary,
  ProjectsUsage,
  ProviderDeleteResult,
  ProviderSetting,
  ProviderSettingList,
  ProviderSettingUpdate,
  ProviderTestResult,
  RequestOptions,
  TtsVoiceList,
} from "./types";

function settingsHeaders(token: string | undefined): Record<string, string> {
  return token ? { "X-Settings-Token": token } : {};
}

export const settingsApi = {
  getProviderSettings: (options?: RequestOptions) =>
    request<ProviderSettingList>("/api/v1/settings/providers", {
      signal: options?.signal,
    }),
  listTencentMpsVoices: (options?: RequestOptions) =>
    request<TtsVoiceList>("/api/v1/settings/providers/tencent_mps/voices", {
      signal: options?.signal,
    }),
  getBillingSummary: (month: string, options?: RequestOptions) =>
    request<BillingSummary>(
      `/api/v1/billing/summary?month=${encodeURIComponent(month)}`,
      { signal: options?.signal },
    ),
  getBillingProjectsUsage: (month?: string | null, options?: RequestOptions) =>
    request<ProjectsUsage>(
      month
        ? `/api/v1/billing/projects-usage?month=${encodeURIComponent(month)}`
        : "/api/v1/billing/projects-usage",
      { signal: options?.signal },
    ),
  updateProviderSetting: (
    providerKey: string,
    input: ProviderSettingUpdate,
    settingsToken?: string,
    options?: RequestOptions,
  ) =>
    request<ProviderSetting>(
      `/api/v1/settings/providers/${encodePathSegment(providerKey)}`,
      {
        method: "PUT",
        headers: settingsHeaders(settingsToken),
        body: JSON.stringify(input),
        signal: options?.signal,
      },
    ),
  deleteProviderSetting: (
    providerKey: string,
    settingsToken?: string,
    options?: RequestOptions,
  ) =>
    request<ProviderDeleteResult>(
      `/api/v1/settings/providers/${encodePathSegment(providerKey)}`,
      {
        method: "DELETE",
        headers: settingsHeaders(settingsToken),
        signal: options?.signal,
      },
    ),
  testProviderSetting: (
    providerKey: string,
    settingsToken?: string,
    options?: RequestOptions,
  ) =>
    request<ProviderTestResult>(
      `/api/v1/settings/providers/${encodePathSegment(providerKey)}/test`,
      {
        method: "POST",
        headers: settingsHeaders(settingsToken),
        signal: options?.signal,
      },
    ),
};
