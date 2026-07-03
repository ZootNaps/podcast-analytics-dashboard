// GET /api/health — the persistent health banner data: per-source freshness +
// real data span, and the review-queue size.

import { healthSummary } from "@/lib/db/queries/health";
import { jsonResponse, withReadDb } from "../_lib/http";

export const dynamic = "force-dynamic";

export function GET(): Promise<Response> {
  return jsonResponse(() => withReadDb((db) => healthSummary(db)));
}
