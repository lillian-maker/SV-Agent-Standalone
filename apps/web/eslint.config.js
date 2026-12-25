import js from "@eslint/js";
import globals from "globals";
import reactHooks from "eslint-plugin-react-hooks";
import reactRefresh from "eslint-plugin-react-refresh";
import tseslint from "typescript-eslint";

const restrictedStorageMessage =
  "Use the fail-soft wrappers in src/features/operationRecovery.ts instead of accessing browser storage directly.";
const restrictedUuidMessage =
  "Use generateClientId() from src/features/operationRecovery.ts instead of calling randomUUID() directly.";

export default tseslint.config(
  { ignores: ["dist", "playwright-report", "test-results"] },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  reactHooks.configs.flat.recommended,
  {
    files: ["**/*.{ts,tsx}"],
    languageOptions: { globals: { ...globals.browser, ...globals.es2023 } },
    plugins: { "react-refresh": reactRefresh },
    rules: {
      "react-refresh/only-export-components": ["warn", { "allowConstantExport": true }],
      "no-restricted-globals": [
        "error",
        { name: "sessionStorage", message: restrictedStorageMessage },
        { name: "localStorage", message: restrictedStorageMessage },
      ],
      "no-restricted-properties": [
        "error",
        { object: "window", property: "sessionStorage", message: restrictedStorageMessage },
        { object: "window", property: "localStorage", message: restrictedStorageMessage },
        { object: "globalThis", property: "sessionStorage", message: restrictedStorageMessage },
        { object: "globalThis", property: "localStorage", message: restrictedStorageMessage },
        { object: "self", property: "sessionStorage", message: restrictedStorageMessage },
        { object: "self", property: "localStorage", message: restrictedStorageMessage },
        { property: "randomUUID", message: restrictedUuidMessage },
      ],
    },
  },
  {
    files: [
      "src/features/operationRecovery.ts",
      "src/test/**/*.{ts,tsx}",
      "src/**/__tests__/**/*.{ts,tsx}",
      "tests/**/*.{ts,tsx}",
    ],
    rules: {
      "no-restricted-globals": "off",
      "no-restricted-properties": "off",
    },
  },
);
