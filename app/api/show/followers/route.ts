// GET /api/show/followers?tf=7d|30d|90d|all — the Spotify followers card:
// current total, net change over the window + trailing week, and the daily series.

import { showFollowers } from "@/lib/db/queries/show";
import { jsonResponse, requireTimeframe, withReadDb } from "../../_lib/http";

export const dynamic = "force-dynamic";

export function GET(request: Request): Promise<Response> {
  return jsonResponse(() => {
    const tf = requireTimeframe(request.url);
    return withReadDb((db) => showFollowers(db, { tf }));
  });
}
