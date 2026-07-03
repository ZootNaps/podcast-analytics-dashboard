import { describe, expect, it } from "vitest";

// Toolchain smoke test: proves the vitest harness itself runs.
// Real tests (backfill, matcher, stitched view) arrive with T1.2+.
describe("vitest harness", () => {
  it("runs TypeScript tests", () => {
    expect(1 + 1).toBe(2);
  });
});
