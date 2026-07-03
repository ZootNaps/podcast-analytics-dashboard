// Small ISO-date utilities shared by lib/metrics/ modules.
//
// All metric dates in this project are TEXT columns in strict ISO form
// (YYYY-MM-DD), which makes plain string comparison ("<", ">=") safe and is
// exactly how the stitched view and the pullers compare dates. These helpers
// keep that invariant honest at the TypeScript boundary.

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

/** True if `value` is a plausible ISO calendar date string (YYYY-MM-DD). */
export function isIsoDate(value: string): boolean {
  if (!ISO_DATE.test(value)) return false;
  // Reject impossible dates like 2026-02-31: round-trip through UTC.
  const [y, m, d] = value.split("-").map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d));
  return (
    dt.getUTCFullYear() === y && dt.getUTCMonth() === m - 1 && dt.getUTCDate() === d
  );
}

/** Throw a plain-language error unless `value` is an ISO date. */
export function assertIsoDate(value: string, what: string): void {
  if (!isIsoDate(value)) {
    throw new Error(
      `${what} must be an ISO date in YYYY-MM-DD form (for example 2024-04-01), ` +
        `but got "${value}". All dates in this project use that format so they ` +
        "can be compared as plain text.",
    );
  }
}

/** Throw a plain-language error unless from <= to (both already ISO dates). */
export function assertOrderedRange(from: string, to: string): void {
  assertIsoDate(from, "The range start ('from')");
  assertIsoDate(to, "The range end ('to')");
  if (from > to) {
    throw new Error(
      `The range start must be on or before the range end, but got from="${from}" ` +
        `and to="${to}". Swap the two dates and try again.`,
    );
  }
}

/** Add (or subtract, when n is negative) whole days to an ISO date. UTC-safe. */
export function addDays(isoDate: string, n: number): string {
  const [y, m, d] = isoDate.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d + n)).toISOString().slice(0, 10);
}
