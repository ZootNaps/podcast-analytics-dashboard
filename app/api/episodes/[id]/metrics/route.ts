// GET /api/episodes/{id}/metrics?tf=7d|30d|90d|all — the full episode analytics
// bundle (tiles, daily trends, launch, distribution, engagement, availability,
// retention). A non-numeric id is a 400; an id with no episode is a 404.

import { episodeMetrics } from "@/lib/db/queries/episode";
import {
  jsonResponse,
  notFound,
  requireIntParam,
  requireTimeframe,
  withReadDb,
} from "../../../_lib/http";

export const dynamic = "force-dynamic";

export function GET(
  request: Request,
  { params }: { params: Promise<{ id: string }> },
): Promise<Response> {
  return jsonResponse(async () => {
    const { id } = await params;
    const episodeId = requireIntParam(id, "episode id");
    const tf = requireTimeframe(request.url);
    return withReadDb((db) => {
      // Pre-check existence so an unknown id is a clean 404 instead of the query
      // layer's thrown Error becoming a 500.
      const exists = db.prepare("SELECT 1 AS v FROM episodes WHERE id = ?").get(episodeId);
      if (!exists) {
        throw notFound(
          `No episode with id ${episodeId} exists. Pick an episode from the episodes list.`,
        );
      }
      return episodeMetrics(db, episodeId, { tf });
    });
  });
}
