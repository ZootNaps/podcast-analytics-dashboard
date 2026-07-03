// POST /api/review/{linkId} — the app's ONLY write path. Body:
//   { action: "confirm" | "reject", episodeId?: number }
// confirm re-points/locks the match (manual, confidence 1.0); reject records the
// decision (manual, confidence 0.0). The write itself lives in
// lib/db/mutations/review.ts, which opens the sole read-write connection.

import { applyReviewAction, type ReviewAction } from "@/lib/db/mutations/review";
import { badRequest, jsonResponse, requireIntParam } from "../../_lib/http";

export const dynamic = "force-dynamic";

export function POST(
  request: Request,
  { params }: { params: Promise<{ linkId: string }> },
): Promise<Response> {
  return jsonResponse(async () => {
    const { linkId } = await params;
    const id = requireIntParam(linkId, "linkId");
    const body = await parseBody(request);

    const action = body.action;
    if (action !== "confirm" && action !== "reject") {
      throw badRequest(
        `Invalid 'action' ${JSON.stringify(action)}. Valid actions are: confirm, reject.`,
      );
    }

    let episodeId: number | undefined;
    if (body.episodeId !== undefined && body.episodeId !== null) {
      episodeId = coerceInt(body.episodeId);
    }

    return applyReviewAction({ action: action as ReviewAction, linkId: id, episodeId });
  });
}

/** Parse the JSON body into an object, or throw a plain-language 400. */
async function parseBody(request: Request): Promise<Record<string, unknown>> {
  let raw: unknown;
  try {
    raw = await request.json();
  } catch {
    throw badRequest(
      "Request body must be valid JSON with an 'action' field ('confirm' or 'reject').",
    );
  }
  if (typeof raw !== "object" || raw === null || Array.isArray(raw)) {
    throw badRequest("Request body must be a JSON object with an 'action' field.");
  }
  return raw as Record<string, unknown>;
}

/** Accept a whole number as a JSON number or numeric string; else a 400. */
function coerceInt(value: unknown): number {
  if (typeof value === "number" && Number.isInteger(value)) return value;
  if (typeof value === "string" && /^\d+$/.test(value)) return Number(value);
  throw badRequest(`Invalid 'episodeId' ${JSON.stringify(value)}. It must be a whole number.`);
}
