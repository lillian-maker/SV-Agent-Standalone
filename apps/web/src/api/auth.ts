import { request } from "./http";
import type { RequestOptions, ResourceTicketOutput } from "./types";

export function issueResourceTicket(resourcePath: string, options?: RequestOptions) {
  return request<ResourceTicketOutput>("/api/v1/auth/resource-tickets", {
    method: "POST",
    body: JSON.stringify({ resource_path: resourcePath }),
    signal: options?.signal,
  });
}

export const authApi = {
  issueResourceTicket,
};
