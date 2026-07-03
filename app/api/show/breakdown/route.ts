// GET /api/show/breakdown?tf=7d|30d|90d|all — the platform-mix panel: each
// source's contribution to the mixed-units Total Plays for the timeframe.

import { platformBreakdown } from "@/lib/db/queries/show";
import { jsonResponse, requireTimeframe, withReadDb } from "../../_lib/http";

export const dynamic = "force-dynamic";

export function GET(request: Request): Promise<Response> {
  return jsonResponse(() => {
    const tf = requireTimeframe(request.url);
    return withReadDb((db) => platformBreakdown(db, { tf }));
  });
}
