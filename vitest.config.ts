import { defineConfig } from "vitest/config";
import path from "node:path";

export default defineConfig({
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "."),
    },
  },
  test: {
    // TS/TSX tests only — Python tests (test_*.py) in the same tree run under pytest.
    include: ["tests/**/*.test.{ts,tsx}", "lib/**/*.test.{ts,tsx}"],
    environment: "node",
    passWithNoTests: true,
  },
});
