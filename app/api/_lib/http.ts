// Shared plumbing for the dashboard's JSON route handlers (T4.2).
//
// Every route is thin: parse + validate inputs here (plain-language 400s), open
// the read-only DB, call a T4.1 query, and return its shape DIRECTLY (no
// envelope). This module owns the three cross-cutting concerns so no route
// repeats them: error → status mapping, the read connection lifecycle, and
// input parsing. It lives under `_lib/` (an underscore-prefixed private folder)
// so Next never treats it as a route.

import type Database from "better-sqlite3";
import { openReadOnlyDb } from "@/lib/db/client";
import { isTimeframe, TIMEFRAMES, type Timeframe } from "@/lib/db/queries/timeframe";

/** An error carrying the HTTP status a route should return for it. */
export class HttpError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
    this.name = "HttpError";
  }
}

export const badRequest = (message: string): HttpError => new HttpError(400, message);
export const notFound = (message: string): HttpError => new HttpError(404, message);

/**
 * Recognize any thrown error that carries an HTTP status (`HttpError` here, or
 * the mutation layer's `ReviewError`) so both map to the right status without
 * this module importing from `lib/`.
 */
function statusError(err: unknown): { status: number; message: string } | null {
  if (
    err instanceof Error &&
    "status" in err &&
    typeof (err as { status: unknown }).status === "number"
  ) {
    return { status: (err as { status: number }).status, message: err.message };
  }
  return null;
}

/**
 * Run `build`, JSON-encode whatever it returns, and translate any thrown error
 * into the right status with a plain-language body — never a stack trace. A
 * status-carrying error keeps its code + message; anything else is an unexpected
 * fault logged server-side and surfaced as a generic 500.
 */
export async function jsonResponse(
  build: () => unknown | Promise<unknown>,
): Promise<Response> {
  try {
    return Response.json(await build());
  } catch (err) {
    const known = statusError(err);
    if (known) {
      return Response.json({ error: known.message }, { status: known.status });
    }
    console.error("[api] unhandled error:", err);
    return Response.json(
      {
        error:
          "Something went wrong reading the dashboard data. The server logs have the details.",
      },
      { status: 500 },
    );
  }
}

/** Open the read-only DB, run `fn`, and always close the connection. */
export function withReadDb<T>(fn: (db: Database.Database) => T): T {
  const db = openReadOnlyDb();
  try {
    return fn(db);
  } finally {
    db.close();
  }
}

/** Parse the required `tf` query param, or throw a 400 naming the valid tokens. */
export function requireTimeframe(url: string): Timeframe {
  const raw = new URL(url).searchParams.get("tf");
  const valid = TIMEFRAMES.join(", ");
  if (raw === null || raw === "") {
    throw badRequest(`Missing required query parameter 'tf'. Valid values are: ${valid}.`);
  }
  if (!isTimeframe(raw)) {
    throw badRequest(`Invalid 'tf' value '${raw}'. Valid values are: ${valid}.`);
  }
  return raw;
}

/** Parse a positive-integer path segment, or throw a 400 naming it. */
export function requireIntParam(raw: string, name: string): number {
  if (!/^\d+$/.test(raw)) {
    throw badRequest(`Invalid ${name} '${raw}'. It must be a positive whole number.`);
  }
  return Number(raw);
}
