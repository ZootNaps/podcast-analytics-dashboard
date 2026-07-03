"use client";

// The match-review interactive island (T4.5).
//
// DATA-FETCH PATTERN (mirrors Overview): the server component (app/review/page.tsx)
// reads the queue directly and hands it here as a plain view model. Actions POST
// to /api/review/{linkId} — the app's only write path — and on success call
// router.refresh() to re-run the server component, so a resolved item simply
// leaves the queue (no optimistic local mutation to keep in sync). The queue list
// is read straight from props; only per-card UI state (selection, in-flight,
// error) lives here, keyed by linkId.

import { useState } from "react";
import { useRouter } from "next/navigation";
import { ReviewList } from "./ReviewList";
import type { ReviewItemView } from "./adapt";

type ActionBody =
  | { action: "confirm"; episodeId: number }
  | { action: "reject" };

async function postAction(linkId: number, body: ActionBody): Promise<void> {
  const res = await fetch(`/api/review/${linkId}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    // Surface the API's own plain-language message when there is one.
    let message = "Couldn't save that decision. Reload the queue and try again.";
    try {
      const data = (await res.json()) as { error?: unknown };
      if (typeof data.error === "string") message = data.error;
    } catch {
      // Non-JSON body — keep the generic message.
    }
    throw new Error(message);
  }
}

export function ReviewQueue({ items }: { items: ReviewItemView[] }) {
  const router = useRouter();
  const [selected, setSelected] = useState<Record<number, number>>({});
  const [busyLinkId, setBusyLinkId] = useState<number | null>(null);
  const [errors, setErrors] = useState<Record<number, string>>({});

  const run = async (linkId: number, body: ActionBody) => {
    setBusyLinkId(linkId);
    setErrors((prev) => {
      const { [linkId]: _drop, ...rest } = prev;
      return rest;
    });
    try {
      await postAction(linkId, body);
      // Re-fetch server-side; the decided link drops out of the queue.
      router.refresh();
    } catch (err) {
      setErrors((prev) => ({
        ...prev,
        [linkId]: err instanceof Error ? err.message : String(err),
      }));
    } finally {
      setBusyLinkId(null);
    }
  };

  const onSelect = (linkId: number, episodeId: number) =>
    setSelected((prev) => ({ ...prev, [linkId]: episodeId }));

  const onConfirm = (linkId: number) => {
    const item = items.find((i) => i.linkId === linkId);
    if (!item) return;
    const episodeId = selected[linkId] ?? item.bestGuessEpisodeId;
    run(linkId, { action: "confirm", episodeId });
  };

  const onReject = (linkId: number) => run(linkId, { action: "reject" });

  return (
    <ReviewList
      items={items}
      selected={selected}
      busyLinkId={busyLinkId}
      errors={errors}
      onSelect={onSelect}
      onConfirm={onConfirm}
      onReject={onReject}
    />
  );
}
