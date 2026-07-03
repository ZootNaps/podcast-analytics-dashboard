// GET /api/show/timeline?tf=7d|30d|90d|all — the plays-over-time chart data.
// Windowed timeframes return three gap-aware daily source series (mode
// "windowed"); "all" returns the stitched monthly timeline with the migration
// boundary + eras (mode "stitched"). The UI discriminates on `mode`.

import { showTimeline } from "@/lib/db/queries/show";
import { jsonResponse, requireTimeframe, withReadDb } from "../../_lib/http";

export const dynamic = "force-dynamic";

export function GET(request: Request): Promise<Response> {
  return jsonResponse(() => {
    const tf = requireTimeframe(request.url);
    return withReadDb((db) => showTimeline(db, { tf }));
  });
}
