// GET /api/show/top-episodes?tf=7d|30d|90d|all — the top-episodes table.
// All-time ranks by Total Plays; windowed ranks by downloads-in-window.

import { topEpisodes } from "@/lib/db/queries/show";
import { jsonResponse, requireTimeframe, withReadDb } from "../../_lib/http";

export const dynamic = "force-dynamic";

export function GET(request: Request): Promise<Response> {
  return jsonResponse(() => {
    const tf = requireTimeframe(request.url);
    return withReadDb((db) => topEpisodes(db, { tf }));
  });
}
