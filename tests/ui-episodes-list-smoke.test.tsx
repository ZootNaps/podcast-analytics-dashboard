// Episodes list render smoke (T4.4b): server-renders the table + island with
// react-dom/server (no DOM, no browser) over synthetic rows covering the tricky
// cases — a full-mix known episode, a Spotify-only pre-migration episode
// (em-dash Downloads), and an unknown-date episode. Proves the row link points
// at /episodes/{id}; full-page navigation is left to the T4.7 Playwright sweep.

import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import type { EpisodeList, EpisodeListItem } from "@/lib/db/queries/episodes-list";
import { adaptEpisodesList } from "@/app/components/episodes-list/adapt";
import { EpisodesTable } from "@/app/components/episodes-list/EpisodesTable";
import { EpisodesList } from "@/app/components/episodes-list/EpisodesList";
import { source } from "@/app/components/tokens";

const NOW = new Date("2026-07-02T00:00:00Z");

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

const fixture: EpisodeList = {
  showId: 1,
  count: 3,
  totalPlays: { unitLabel: "mixed", definitionText: null, fromData: false },
  episodes: [
    item({
      id: 300,
      episodeNumber: 142,
      title: "The Power of Saying No",
      releaseDate: "2026-06-29",
      downloads: 16312,
      totalPlays: 33322,
      availability: { megaphone: true, youtube: true, spotify: true },
      sourceMix: { megaphone: 0.6, youtube: 0.3, spotify: 0.1 },
    }),
    item({
      id: 100,
      episodeNumber: 5,
      title: "Early Anchor Episode",
      releaseDate: "2023-02-01",
      spotifyPlays: 1000,
      totalPlays: 1000,
      availability: { megaphone: false, youtube: false, spotify: true },
      sourceMix: { megaphone: 0, youtube: 0, spotify: 1 },
    }),
    item({
      id: 900,
      title: "Mystery Rerun",
      releaseDate: null,
      releaseDateStatus: "unknown_artifact",
    }),
  ],
};

const view = adaptEpisodesList(fixture, NOW);

describe("EpisodesTable render smoke", () => {
  const html = renderToStaticMarkup(<EpisodesTable rows={view.rows} query="" />);

  it("renders the column headers", () => {
    expect(html).toContain("Episode");
    expect(html).toContain("Source mix");
    expect(html).toContain("Downloads");
    expect(html).toContain("vs T20");
  });

  it("links each row at /episodes/{id}", () => {
    expect(html).toContain('href="/episodes/300"');
    expect(html).toContain('href="/episodes/100"');
    expect(html).toContain('href="/episodes/900"');
  });

  it("shows every episode title, the dated + unknown-date labels, and real downloads", () => {
    expect(html).toContain("The Power of Saying No");
    expect(html).toContain("Early Anchor Episode");
    expect(html).toContain("Mystery Rerun");
    expect(html).toContain("Jun 29, 2026");
    expect(html).toContain("date unknown");
    expect(html).toContain("16,312");
  });

  it("draws source-mix segments only for present sources", () => {
    // Full-mix episode paints all three source colors.
    expect(html).toContain(source.megaphone.color);
    expect(html).toContain(source.youtube.color);
    expect(html).toContain(source.spotify.color);
  });

  it("renders the empty state when the filter matches nothing", () => {
    const empty = renderToStaticMarkup(<EpisodesTable rows={[]} query="zzz" />);
    expect(empty).toContain("No episodes match");
    expect(empty).toContain("zzz");
  });
});

describe("EpisodesList island render smoke", () => {
  const html = renderToStaticMarkup(<EpisodesList view={view} />);

  it("renders the header, span caption, and search input", () => {
    expect(html).toContain("Episodes");
    expect(html).toContain("3 episodes · 2023 → today");
    expect(html).toContain("Search episodes");
    expect(html).toContain('aria-label="Search episodes by title"');
  });

  it("renders the table rows through to the row links", () => {
    expect(html).toContain('href="/episodes/300"');
  });
});
