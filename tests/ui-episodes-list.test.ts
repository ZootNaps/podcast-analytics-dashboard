// Episodes list adapter tests (T4.4b): the pure view-model builder + title
// filter, plus one end-to-end pass driving the real read query against the
// seeded fixture DB (proves order preservation + availability → em-dash).

import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { createMigratedTmpDb, type TmpDb } from "./helpers/tmpdb";
import { EP, seedDashboardFixture } from "./helpers/fixture";
import { listEpisodes } from "@/lib/db/queries/episodes-list";
import type { EpisodeList, EpisodeListItem } from "@/lib/db/queries/episodes-list";
import { adaptEpisodesList, filterEpisodeRows } from "@/app/components/episodes-list/adapt";
import { source } from "@/app/components/tokens";
import { EMDASH } from "@/app/components/format";

const NOW = new Date("2026-07-02T00:00:00Z");

/** Minimal EpisodeListItem factory — all zero/absent by default; override as needed. */
function item(over: Partial<EpisodeListItem> & { id: number }): EpisodeListItem {
  return {
    id: over.id,
    title: over.title ?? `Episode ${over.id}`,
    episodeNumber: over.episodeNumber ?? null,
    releaseDate: over.releaseDate ?? null,
    releaseDateStatus: over.releaseDateStatus ?? "known",
    durationS: over.durationS ?? null,
    downloads: over.downloads ?? 0,
    spotifyPlays: over.spotifyPlays ?? 0,
    youtubeViews: over.youtubeViews ?? 0,
    totalPlays: over.totalPlays ?? 0,
    availability: over.availability ?? { megaphone: false, youtube: false, spotify: false },
    sourceMix: over.sourceMix ?? { megaphone: 0, youtube: 0, spotify: 0 },
  };
}

function list(episodes: EpisodeListItem[]): EpisodeList {
  return {
    showId: 1,
    count: episodes.length,
    episodes,
    totalPlays: { unitLabel: "mixed", definitionText: null, fromData: false },
  };
}

describe("adaptEpisodesList — row shaping", () => {
  const threeSource = item({
    id: 300,
    episodeNumber: 142,
    title: "The Power of Saying No",
    releaseDate: "2026-06-29",
    downloads: 16312,
    totalPlays: 33322,
    availability: { megaphone: true, youtube: true, spotify: true },
    sourceMix: { megaphone: 0.6, youtube: 0.3, spotify: 0.1 },
  });
  const spotifyOnly = item({
    id: 100,
    episodeNumber: 5,
    title: "Early Anchor Episode",
    releaseDate: "2023-02-01",
    spotifyPlays: 1000,
    totalPlays: 1000,
    availability: { megaphone: false, youtube: false, spotify: true },
    sourceMix: { megaphone: 0, youtube: 0, spotify: 1 },
  });
  const unknownDate = item({
    id: 900,
    title: "Mystery Rerun",
    releaseDate: null,
    releaseDateStatus: "unknown_artifact",
  });

  const view = adaptEpisodesList(list([threeSource, spotifyOnly, unknownDate]), NOW);

  it("preserves the query's order and count", () => {
    expect(view.count).toBe(3);
    expect(view.rows.map((r) => r.id)).toEqual([300, 100, 900]);
  });

  it("builds the href, number, and dated label for a known-date episode", () => {
    const r = view.rows[0];
    expect(r.href).toBe("/episodes/300");
    expect(r.numberLabel).toBe("142");
    expect(r.dateUnknown).toBe(false);
    expect(r.dateLabel).toBe("Jun 29, 2026");
    expect(r.downloadsLabel).toBe("16,312");
    // Three present sources → three mix segments, in canonical order.
    expect(r.mix.map((s) => s.color)).toEqual([
      source.megaphone.color,
      source.youtube.color,
      source.spotify.color,
    ]);
  });

  it("shows an em dash for Downloads when Megaphone isn't a source, and only present mix segments", () => {
    const r = view.rows[1];
    expect(r.downloadsLabel).toBe(EMDASH);
    expect(r.mix).toHaveLength(1);
    expect(r.mix[0].color).toBe(source.spotify.color);
    expect(r.mix[0].width).toBe("100%");
  });

  it("flags unknown-date episodes with a quiet caption and an em-dash number", () => {
    const r = view.rows[2];
    expect(r.dateUnknown).toBe(true);
    expect(r.dateLabel).toBe("date unknown");
    expect(r.numberLabel).toBe(EMDASH);
    expect(r.mix).toEqual([]); // no data → no segments
    expect(r.downloadsLabel).toBe(EMDASH);
  });
});

describe("adaptEpisodesList — span caption", () => {
  it("spans earliest known year → 'today' when the latest is the current year", () => {
    const view = adaptEpisodesList(
      list([
        item({ id: 2, releaseDate: "2026-06-29" }),
        item({ id: 1, releaseDate: "2017-01-02" }),
      ]),
      NOW,
    );
    expect(view.spanLabel).toBe("2 episodes · 2017 → today");
  });

  it("uses the latest year (not 'today') when the newest episode predates the current year", () => {
    const view = adaptEpisodesList(list([item({ id: 1, releaseDate: "2019-05-01" })]), NOW);
    expect(view.spanLabel).toBe("1 episode · 2019 → 2019");
  });

  it("omits the year span when no episode has a known date", () => {
    const view = adaptEpisodesList(
      list([item({ id: 1, releaseDate: null, releaseDateStatus: "unknown_artifact" })]),
      NOW,
    );
    expect(view.spanLabel).toBe("1 episode");
  });
});

describe("filterEpisodeRows", () => {
  const rows = adaptEpisodesList(
    list([
      item({ id: 1, title: "Alpha Beta Gamma", releaseDate: "2026-01-01" }),
      item({ id: 2, title: "Delta Epsilon", releaseDate: "2025-01-01" }),
    ]),
    NOW,
  ).rows;

  it("returns every row for an empty or whitespace query", () => {
    expect(filterEpisodeRows(rows, "")).toHaveLength(2);
    expect(filterEpisodeRows(rows, "   ")).toHaveLength(2);
  });

  it("matches case-insensitively on the title, trimming the query", () => {
    expect(filterEpisodeRows(rows, "  BETA ").map((r) => r.id)).toEqual([1]);
    expect(filterEpisodeRows(rows, "epsilon").map((r) => r.id)).toEqual([2]);
  });

  it("returns nothing when no title matches", () => {
    expect(filterEpisodeRows(rows, "zzz")).toEqual([]);
  });
});

describe("adaptEpisodesList — over the real read query", () => {
  let tmp: TmpDb;
  beforeEach(() => {
    tmp = createMigratedTmpDb("podcast-episodes-list-");
    const db = tmp.open();
    seedDashboardFixture(db);
    db.close();
  });
  afterEach(() => tmp.cleanup());

  it("adapts the reverse-chronological roster newest-first with honest downloads", () => {
    const db = tmp.open();
    const view = adaptEpisodesList(listEpisodes(db), NOW);
    db.close();

    expect(view.count).toBe(18);
    // Newest is the Spotify-only review candidate (2026-05-26) — no Megaphone.
    const first = view.rows[0];
    expect(first.id).toBe(EP.reviewCandidate);
    expect(first.href).toBe(`/episodes/${EP.reviewCandidate}`);
    expect(first.downloadsLabel).toBe(EMDASH);
    // Oldest is the 2023 pre-migration episode; the span opens in 2023.
    expect(view.rows[view.rows.length - 1].id).toBe(EP.preMigrationSpotifyOnly);
    expect(view.spanLabel).toBe("18 episodes · 2023 → today");

    // The three-source episode shows real downloads (summed daily) and a full 3-color mix.
    const ep300 = view.rows.find((r) => r.id === EP.threeSource)!;
    expect(ep300.downloadsLabel).toBe("2,000");
    expect(ep300.mix).toHaveLength(3);
  });
});
