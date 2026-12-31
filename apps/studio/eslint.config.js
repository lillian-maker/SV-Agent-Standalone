import js from "@eslint/js";
import globals from "globals";
import reactHooks from "eslint-plugin-react-hooks";
import reactRefresh from "eslint-plugin-react-refresh";
import tseslint from "typescript-eslint";

import studioDesignPlugin from "./scripts/eslint-plugin-studio-design.mjs";
import studioI18nPlugin from "./scripts/eslint-plugin-studio-i18n.mjs";

const restrictedStorageMessage =
  "Do not access browser storage directly. Never persist tokens in localStorage, sessionStorage, or IndexedDB.";
const restrictedUuidMessage =
  "Use generateClientId() from src/features/operationRecovery.ts instead of calling randomUUID() directly.";
const restrictedConfirmMessage =
  "Do not call window.confirm() directly; use an accessible dialog component.";
const restrictedFetchMessage =
  "Pages and components must not call fetch directly; go through src/api/.";
const restrictedEndpointMessage =
  "Browser Studio code must never call /api/desktop/v1 or /mcp/v1.";

export default tseslint.config(
  { ignores: ["dist", "playwright-report", "test-results"] },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  reactHooks.configs.flat.recommended,
  {
    files: ["**/*.{ts,tsx}"],
    languageOptions: { globals: { ...globals.browser, ...globals.es2023 } },
    plugins: {
      "react-refresh": reactRefresh,
      "studio-i18n": studioI18nPlugin,
      "studio-design": studioDesignPlugin,
    },
    rules: {
      "react-refresh/only-export-components": ["warn", { allowConstantExport: true }],
      "no-restricted-imports": [
        "error",
        {
          paths: [
            "react-router",
            "react-router-dom",
          ].map((name) => ({
            name,
            importNames: [
              // Original 12 Data Router APIs
              "useLoaderData",
              "useActionData",
              "useFetcher",
              "useBlocker",
              "useNavigation",
              "useRevalidator",
              "useRouteError",
              "useMatches",
              "Await",
              "ScrollRestoration",
              "createBrowserRouter",
              "RouterProvider",
              // Coordinator-specified Data Router APIs
              "useSubmit",
              "Form",
              "useFormAction",
              "useRouteLoaderData",
              "useFetchers",
              "useAsyncValue",
              "useAsyncError",
              "unstable_usePrompt",
              "useViewTransitionState",
              "createHashRouter",
              "createMemoryRouter",
              "createStaticRouter",
              "createRoutesFromElements",
              "createRoutesFromChildren",
              // Remaining react-router / react-router-dom 7.18.8 Data Router / Framework / SSR-only exports
              "HydratedRouter",
              "StaticRouterProvider",
              "createStaticHandler",
              "createRoutesStub",
              "RouterContextProvider",
              "createContext",
              "createRequestHandler",
              "ServerRouter",
              "Links",
              "Meta",
              "Scripts",
              "PrefetchPageLinks",
              "data",
              "redirect",
              "redirectDocument",
              "replace",
              "isRouteErrorResponse",
              "unstable_useRoute",
              "unstable_useRouterState",
              "unstable_RSCStaticRouter",
              "unstable_routeRSCServerRequest",
              "IDLE_BLOCKER",
              "IDLE_FETCHER",
              "IDLE_NAVIGATION",
              "UNSAFE_DataRouterContext",
              "UNSAFE_DataRouterStateContext",
              "UNSAFE_FetchersContext",
              "UNSAFE_createRouter",
              "UNSAFE_useScrollRestoration",
              "UNSAFE_useFogOFWarDiscovery",
              "UNSAFE_RemixErrorBoundary",
              "UNSAFE_RSCDefaultRootErrorBoundary",
            ],
            message:
              "Data Router APIs are forbidden in apps/studio because createBrowserRouter/RouterProvider pull ~16 kB gzip of unused runtime into the entry chunk. Use BrowserRouter + Routes + React.lazy (see handoffs/F1-BUNDLE.md for alternatives, e.g. beforeunload + in-app ConfirmDialog instead of useBlocker).",
          })),
        },
      ],
      "no-restricted-globals": [
        "error",
        { name: "sessionStorage", message: restrictedStorageMessage },
        { name: "localStorage", message: restrictedStorageMessage },
        { name: "indexedDB", message: restrictedStorageMessage },
        { name: "confirm", message: restrictedConfirmMessage },
      ],
      "no-restricted-properties": [
        "error",
        { object: "window", property: "sessionStorage", message: restrictedStorageMessage },
        { object: "window", property: "localStorage", message: restrictedStorageMessage },
        { object: "window", property: "indexedDB", message: restrictedStorageMessage },
        { object: "globalThis", property: "sessionStorage", message: restrictedStorageMessage },
        { object: "globalThis", property: "localStorage", message: restrictedStorageMessage },
        { object: "globalThis", property: "indexedDB", message: restrictedStorageMessage },
        { object: "self", property: "sessionStorage", message: restrictedStorageMessage },
        { object: "self", property: "localStorage", message: restrictedStorageMessage },
        { object: "self", property: "indexedDB", message: restrictedStorageMessage },
        { object: "window", property: "confirm", message: restrictedConfirmMessage },
        { object: "globalThis", property: "confirm", message: restrictedConfirmMessage },
        { object: "self", property: "confirm", message: restrictedConfirmMessage },
        { property: "randomUUID", message: restrictedUuidMessage },
      ],
      "no-restricted-syntax": [
        "error",
        {
          selector: "Literal[value=/\\/api\\/desktop\\/v1|\\/mcp\\/v1/]",
          message: restrictedEndpointMessage,
        },
        {
          selector: "TemplateElement[value.raw=/\\/api\\/desktop\\/v1|\\/mcp\\/v1/]",
          message: restrictedEndpointMessage,
        },
      ],
    },
  },
  {
    files: ["src/**/*.{ts,tsx}"],
    ignores: [
      "src/api/generated/**",
      "src/mocks/**",
      "src/test/**/*.{ts,tsx}",
      "src/**/__tests__/**/*.{ts,tsx}",
      "src/**/*.test.{ts,tsx}",
    ],
    rules: {
      "studio-design/no-color-literals": "error",
      "studio-design/no-tailwind-arbitrary-values": "error",
      "studio-design/no-inline-visual-style": "error",
      "studio-design/no-native-form-controls": "error",
      "studio-design/no-ambiguous-size-scale": "error",
    },
  },
  {
    files: ["src/**/*.tsx"],
    ignores: [
      "src/test/**/*.{ts,tsx}",
      "src/**/__tests__/**/*.{ts,tsx}",
      "src/**/*.test.{ts,tsx}",
    ],
    rules: {
      "studio-i18n/no-literal-jsx-text": "error",
    },
  },
  {
    files: ["src/features/**/*.{ts,tsx}", "src/components/**/*.{ts,tsx}", "src/app/**/*.{ts,tsx}"],
    ignores: [
      "src/features/events/useProjectEventStream.ts",
      "src/**/__tests__/**/*.{ts,tsx}",
      "src/**/*.test.{ts,tsx}",
    ],
    rules: {
      "no-restricted-globals": [
        "error",
        { name: "fetch", message: restrictedFetchMessage },
        { name: "sessionStorage", message: restrictedStorageMessage },
        { name: "localStorage", message: restrictedStorageMessage },
        { name: "indexedDB", message: restrictedStorageMessage },
        { name: "confirm", message: restrictedConfirmMessage },
      ],
      "no-restricted-properties": [
        "error",
        { object: "window", property: "fetch", message: restrictedFetchMessage },
        { object: "globalThis", property: "fetch", message: restrictedFetchMessage },
        { object: "self", property: "fetch", message: restrictedFetchMessage },
        { object: "window", property: "sessionStorage", message: restrictedStorageMessage },
        { object: "window", property: "localStorage", message: restrictedStorageMessage },
        { object: "window", property: "indexedDB", message: restrictedStorageMessage },
        { object: "globalThis", property: "sessionStorage", message: restrictedStorageMessage },
        { object: "globalThis", property: "localStorage", message: restrictedStorageMessage },
        { object: "globalThis", property: "indexedDB", message: restrictedStorageMessage },
        { object: "self", property: "sessionStorage", message: restrictedStorageMessage },
        { object: "self", property: "localStorage", message: restrictedStorageMessage },
        { object: "self", property: "indexedDB", message: restrictedStorageMessage },
        { object: "window", property: "confirm", message: restrictedConfirmMessage },
        { object: "globalThis", property: "confirm", message: restrictedConfirmMessage },
        { object: "self", property: "confirm", message: restrictedConfirmMessage },
        { property: "randomUUID", message: restrictedUuidMessage },
      ],
    },
  },
  {
    files: ["src/api/http.ts", "src/api/generated/**"],
    rules: {
      "no-restricted-syntax": "off",
    },
  },
  {
    files: ["src/**/routes.tsx", "src/app/router.tsx"],
    rules: {
      "react-refresh/only-export-components": "off",
    },
  },
  {
    files: ["scripts/**/*.mjs"],
    languageOptions: { globals: { ...globals.node } },
  },
  {
    files: [
      "src/features/operationRecovery.ts",
      "src/test/**/*.{ts,tsx}",
      "src/mocks/**/*.{ts,tsx}",
      "src/**/__tests__/**/*.{ts,tsx}",
      "tests/**/*.{ts,tsx}",
    ],
    rules: {
      "no-restricted-globals": "off",
      "no-restricted-properties": "off",
      "no-restricted-syntax": "off",
    },
  },
);
