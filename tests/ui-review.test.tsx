// Match-review UI (T4.5): pure-adapter tests + render smoke for the presentational
// pieces. Drives the real reviewQueue against the seeded fixture, adapts it, and
// server-renders with react-dom/server (no DOM, no browser). The confirm/reject
// API loop itself is already covered end-to-end by tests/api-review.test.ts and
// tests/mutations-review.test.ts, so this file only covers what the UI adds:
// the view-model formatting and the card/empty-state markup.

import { describe, expect, it, beforeEach, afterEach } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { reviewQueue } from "@/lib/db/queries/review";
import { adaptReviewQueue, type ReviewItemView } from "@/app/components/review/adapt";
import { ReviewList } from "@/app/components/review/ReviewList";
import { AllClearCard } from "@/app/components/review/AllClearCard";
import { createMigratedTmpDb, type TmpDb } from "./helpers/tmpdb";
import { EP, seedDashboardFixture } from "./helpers/fixture";

let tmp: TmpDb;

beforeEach(() => {
  tmp = createMigratedTmpDb("podcast-ui-review-");
  const db = tmp.open();
  seedDashboardFixture(db);
  db.close();
});
afterEach(() => tmp.cleanup());

function seededView(): ReviewItemView[] {
  const db = tmp.open();
  const view = adaptReviewQueue(reviewQueue(db));
  db.close();
  return view;
}

const noop = () => {};
const renderList = (items: ReviewItemView[], overrides: Partial<Parameters<typeof ReviewList>[0]> = {}) =>
  renderToStaticMarkup(
    <ReviewList
      items={items}
      selected={{}}
      busyLinkId={null}
      errors={{}}
      onSelect={noop}
      onConfirm={noop}
      onReject={noop}
      {...overrides}
    />,
  );

describe("adaptReviewQueue", () => {
  it("maps the fixture's ambiguous link to a labeled, decision-ready view model", () => {
    const view = seededView();
    expect(view).toHaveLength(1);
    const item = view[0];

    expect(item.platformLabel).toBe("Spotify");
    expect(item.confidenceLabel).toBe("60% confidence"); // fixture match_confidence 0.6
    expect(item.matchMethodLabel).toBe("matched by title + date");
    expect(item.matchedAtLabel).toBe("Flagged May 30, 2026");
    expect(item.bestGuessEpisodeId).toBe(EP.needsReview);
  });

  it("lists the best guess first, then nearby-date candidates as options", () => {
    const item = seededView()[0];

    expect(item.options).toHaveLength(2);
    const best = item.options[0];
    expect(best.episodeId).toBe(EP.needsReview);
    expect(best.title).toBe("Ambiguous Episode");
    expect(best.dateLabel).toBe("May 25, 2026");
    expect(best.episodeNumberLabel).toBe(`Ep ${EP.needsReview}`);
    expect(best.isBestGuess).toBe(true);

    const candidate = item.options.find((o) => o.episodeId === EP.reviewCandidate);
    expect(candidate).toBeDefined();
    expect(candidate?.title).toBe("Nearby Episode");
    expect(candidate?.isBestGuess).toBe(false);
  });
});

describe("ReviewList render smoke", () => {
  it("renders the ambiguous card: platform, confidence, both options, and both actions", () => {
    const html = renderList(seededView());

    expect(html).toContain("Spotify link");
    expect(html).toContain("60% confidence");
    expect(html).toContain("Ambiguous Episode"); // best guess
    expect(html).toContain("Nearby Episode"); //    candidate
    expect(html).toContain("current best guess");
    expect(html).toContain('type="radio"');
    expect(html).toContain("Confirm match");
    expect(html).toContain("Reject");
  });

  it("disables actions and shows the saving state while a link is in flight", () => {
    const view = seededView();
    const html = renderList(view, { busyLinkId: view[0].linkId });
    expect(html).toContain("Saving…");
    expect(html).toContain("disabled");
  });

  it("surfaces a per-card error message in an alert", () => {
    const view = seededView();
    const html = renderList(view, {
      errors: { [view[0].linkId]: "Episode 501 already has a Spotify link." },
    });
    expect(html).toContain('role="alert"');
    expect(html).toContain("already has a Spotify link");
  });
});

describe("AllClearCard render smoke", () => {
  it("shows the friendly all-clear state with a link back to Overview", () => {
    const html = renderToStaticMarkup(<AllClearCard />);
    expect(html).toContain("No matches waiting for review");
    expect(html).toContain('href="/"');
    expect(html).toContain("Back to Overview");
  });
});
