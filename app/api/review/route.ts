// GET /api/review — the episode-match review queue: links awaiting human
// confirm/reject, each with episode context and nearby-date candidates.

import { reviewQueue } from "@/lib/db/queries/review";
import { jsonResponse, withReadDb } from "../_lib/http";

export const dynamic = "force-dynamic";

export function GET(): Promise<Response> {
  return jsonResponse(() => withReadDb((db) => reviewQueue(db)));
}
