import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterAll, afterEach, beforeAll } from "vitest";

import { clearCsrfToken, registerUnauthorizedHandler } from "../api/http";
import { resetStorageDegradedForTests } from "../features/operationRecovery";
import { resetStudioMockState } from "../mocks/handlers";
import { server } from "../mocks/server";

beforeAll(() => server.listen({ onUnhandledRequest: "error" }));
afterEach(() => {
  cleanup();
  server.resetHandlers();
  resetStudioMockState();
  resetStorageDegradedForTests();
  clearCsrfToken();
  registerUnauthorizedHandler(null);
  sessionStorage.clear();
  localStorage.clear();
});
afterAll(() => server.close());
