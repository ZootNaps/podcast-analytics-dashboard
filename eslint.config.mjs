import { defineConfig, globalIgnores } from "eslint/config";
import nextCoreWebVitals from "eslint-config-next/core-web-vitals";

export default defineConfig([
  globalIgnores([
    ".next/**",
    "node_modules/**",
    ".venv/**",
    "pullers/**", // Python — linted by ruff, not eslint
    "scripts/**/*.py",
    "data/**",
    "next-env.d.ts",
  ]),
  ...nextCoreWebVitals,
]);
