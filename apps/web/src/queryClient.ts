import { QueryClient } from "@tanstack/react-query";

import { ApiProblem } from "./api/client";

export function shouldRetryQuery(failureCount: number, error: unknown): boolean {
  if (
    error instanceof ApiProblem &&
    error.problem.status >= 400 &&
    error.problem.status < 500
  ) {
    return false;
  }
  return failureCount < 1;
}

export function createAppQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        retry: shouldRetryQuery,
        refetchOnWindowFocus: false,
      },
    },
  });
}
