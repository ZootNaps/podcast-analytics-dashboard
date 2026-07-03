// Pure number/date/delta formatting for the dashboard UI (T4.3).
//
// The read layer hands the UI raw numbers + a Delta {pct, direction}; these
// helpers turn them into the exact display strings the handoff shows, in one
// tested place so no component formats ad hoc. All locale output is en-US and
// all date math is UTC (the metric dates are UTC ISO days — formatting in local
// time would shift a date across midnight).

import type { Delta } from "@/lib/db/queries/types";
import { colors } from "./tokens";

const intFmt = new Intl.NumberFormat("en-US");
// 3 significant figures matches the handoff's big tiles: 1.99M, 526K, 48.9K.
const compactFmt = new Intl.NumberFormat("en-US", {
  notation: "compact",
  maximumSignificantDigits: 3,
});

/** The dash shown wherever a value is unknown (null). */
export const EMDASH = "—";

/**
 * A count for a KPI value or table cell. Large magnitudes (>= 100,000) use
 * compact notation (1.99M, 526K) to match the handoff's big all-time tiles;
 * everything smaller is a full grouped integer (24,180). null renders as an
 * em dash — never a fabricated 0.
 */
export function formatCount(n: number | null | undefined): string {
  if (n === null || n === undefined) return EMDASH;
  return Math.abs(n) >= 100_000 ? compactFmt.format(n) : intFmt.format(Math.round(n));
}

/** A signed count, e.g. "+92" / "-14" (used by the followers "this wk" pill). */
export function formatSigned(n: number | null | undefined): string {
  if (n === null || n === undefined) return EMDASH;
  const body = formatCount(Math.abs(n));
  return n < 0 ? `-${body}` : `+${body}`;
}

/** Watch-hours value with its unit suffix ("48.9K h", "312 h"). */
export function formatHours(h: number | null | undefined): string {
  if (h === null || h === undefined) return EMDASH;
  return `${formatCount(h)} h`;
}

/** Seconds -> "13m 42s" (or "1h 07m" past an hour). Used by Avg. View Duration. */
export function formatDurationSeconds(s: number | null | undefined): string {
  if (s === null || s === undefined) return EMDASH;
  const total = Math.round(s);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const sec = total % 60;
  if (h > 0) return `${h}h ${String(m).padStart(2, "0")}m`;
  return `${m}m ${String(sec).padStart(2, "0")}s`;
}

/** A share (0..1) as a one-decimal percent ("62.8%"). */
export function formatShare(fraction: number): string {
  return `${(fraction * 100).toFixed(1)}%`;
}

/**
 * A share (0..1) as a clean CSS width percent — rounded to 2 decimals with
 * trailing zeros stripped, so 0.3 becomes "30%" (not "30.000000000000004%").
 */
export function formatPctWidth(fraction: number): string {
  return `${+(fraction * 100).toFixed(2)}%`;
}

/** Build a UTC Date from an ISO day/timestamp so formatting never shifts a date. */
function utcDate(iso: string): Date {
  const day = iso.slice(0, 10);
  const [y, m, d] = day.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d));
}

/** ISO day -> "Oct 6" (short month + day, no leading zero). */
export function formatShortDate(iso: string | null | undefined): string {
  if (!iso) return EMDASH;
  return utcDate(iso).toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  });
}

/** ISO day -> "Apr 2024" (short month + year). */
export function formatMonthYear(iso: string | null | undefined): string {
  if (!iso) return EMDASH;
  return utcDate(iso).toLocaleDateString("en-US", {
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  });
}

/** Visual style for a delta pill (▲/▼/— + green/red/neutral). */
export interface DeltaDisplay {
  arrow: "▲" | "▼" | "—";
  text: string;
  color: string;
  bg: string;
}

/**
 * Render a Delta for a KPI/table pill.
 *
 *   - "all-time" timeframe (no baseline): pass a `neutralCaption` (e.g. the
 *     tile's coverage caption) — the pill is a neutral em-dash carrying it.
 *   - pct present: signed one-decimal percent with a matching up/down color.
 *   - direction up/down but pct null (rose from zero): "new" / "gone".
 *   - flat with no pct: neutral em dash.
 */
export function formatDelta(delta: Delta, neutralCaption?: string): DeltaDisplay {
  if (neutralCaption !== undefined) {
    return { arrow: EMDASH, text: neutralCaption, color: colors.neutralText, bg: colors.neutralBg };
  }
  if (delta.pct === null) {
    if (delta.direction === "up") {
      return { arrow: "▲", text: "new", color: colors.positiveText, bg: colors.positiveBg };
    }
    if (delta.direction === "down") {
      return { arrow: "▼", text: "gone", color: colors.negativeText, bg: colors.negativeBg };
    }
    return { arrow: EMDASH, text: EMDASH, color: colors.neutralText, bg: colors.neutralBg };
  }
  const pctText = `${Math.abs(delta.pct).toFixed(1)}%`;
  if (delta.direction === "up") {
    return { arrow: "▲", text: pctText, color: colors.positiveText, bg: colors.positiveBg };
  }
  if (delta.direction === "down") {
    return { arrow: "▼", text: pctText, color: colors.negativeText, bg: colors.negativeBg };
  }
  return { arrow: EMDASH, text: pctText, color: colors.neutralText, bg: colors.neutralBg };
}
