// GET /api/show/kpis?tf=7d|30d|90d|all — the 8 Overview KPI tiles + the labeled
// mixed-units Total Plays composite for the timeframe.

import { showKpis } from "@/lib/db/queries/show";
import { jsonResponse, requireTimeframe, withReadDb } from "../../_lib/http";

export const dynamic = "force-dynamic";

export function GET(request: Request): Promise<Response> {
  return jsonResponse(() => {
    const tf = requireTimeframe(request.url);
    return withReadDb((db) => showKpis(db, { tf }));
  });
}
