import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterAll, afterEach, beforeAll } from "vitest";

import { clearCsrfToken, registerUnauthorizedHandler } from "../api/http";
import { resetNetworkStatusForTests } from "../api/networkStatus";
import { resetStorageDegradedForTests } from "../features/operationRecovery";
import { loadLocaleMessages } from "../i18n/messages";
import { resetStudioMockState } from "../mocks/handlers";
import { server } from "../mocks/server";

beforeAll(async () => {
  server.listen({ onUnhandledRequest: "error" });
  await loadLocaleMessages("en-US");
});
afterEach(() => {
  cleanup();
  server.resetHandlers();
  resetStudioMockState();
  resetStorageDegradedForTests();
  resetNetworkStatusForTests();
  clearCsrfToken();
  registerUnauthorizedHandler(null);
  sessionStorage.clear();
  localStorage.clear();
});
afterAll(() => server.close());
