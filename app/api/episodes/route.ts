// GET /api/episodes — the reverse-chronological episodes roster (T4.4b), each
// with lifetime per-source values, Total Plays, source mix, and availability.

import { listEpisodes } from "@/lib/db/queries/episodes-list";
import { jsonResponse, withReadDb } from "../_lib/http";

export const dynamic = "force-dynamic";

export function GET(): Promise<Response> {
  return jsonResponse(() => withReadDb((db) => listEpisodes(db)));
}
