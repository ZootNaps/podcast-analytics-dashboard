// The app shell (T4.3): a fixed 236px sidebar + a scrollable main column, shared
// by every dashboard page. The sidebar shows the KPN block, a static show
// switcher, the nav (Overview + Episodes are live routes; Audience/Platforms/
// Reports are present-but-disabled per the design review), the live
// Connected-sources status (from /api/health), and the Apple-inside-Megaphone
// footnote.

import Link from "next/link";
import { colors, radii, layout, theme } from "./tokens";
import type { ConnectedSource } from "./overview/adapt";

type NavId = "overview" | "episodes" | "audience" | "platforms" | "reports";

const NAV: { id: NavId; label: string; href?: string; disabled?: boolean }[] = [
  { id: "overview", label: "Overview", href: "/" },
  { id: "episodes", label: "Episodes", href: "/episodes" },
  { id: "audience", label: "Audience", disabled: true },
  { id: "platforms", label: "Platforms", disabled: true },
  { id: "reports", label: "Reports", disabled: true },
];

function NavItem({ item, active }: { item: (typeof NAV)[number]; active: boolean }) {
  const base: React.CSSProperties = {
    display: "flex",
    alignItems: "center",
    gap: 11,
    padding: "9px 11px",
    borderRadius: 10,
    fontSize: 13,
    textDecoration: "none",
  };
  const glyph = (filled: boolean, color: string) =>
    filled ? (
      <span style={{ width: 15, height: 15, borderRadius: 5, background: "currentColor", opacity: 0.9 }} />
    ) : (
      <span style={{ width: 15, height: 15, borderRadius: 5, border: `1.5px solid ${color}` }} />
    );

  if (active) {
    return (
      <a style={{ ...base, fontWeight: 700, background: theme.accentSoft, color: theme.accent }} aria-current="page">
        {glyph(true, theme.accent)}
        {item.label}
      </a>
    );
  }
  if (item.disabled) {
    return (
      <span
        aria-disabled="true"
        title="Coming later"
        style={{ ...base, fontWeight: 600, color: colors.textFaintAlt, cursor: "default", opacity: 0.75 }}
      >
        {glyph(false, "#D7D3CA")}
        {item.label}
      </span>
    );
  }
  return (
    <Link href={item.href ?? "#"} style={{ ...base, fontWeight: 600, color: colors.textSecondaryAlt }}>
      {glyph(false, "#C7C3BA")}
      {item.label}
    </Link>
  );
}

export function Shell({
  connectedSources,
  active,
  children,
}: {
  connectedSources: ConnectedSource[];
  /** Nav item to mark active. Omitted on URL-only pages (e.g. /review), which
   *  are absent from the sidebar nav — no item should light up there. */
  active?: NavId;
  children: React.ReactNode;
}) {
  return (
    <div style={{ display: "flex", height: "100vh", overflow: "hidden" }}>
      <aside
        style={{
          width: layout.sidebarWidth,
          flex: "none",
          background: colors.cardBg,
          borderRight: `1px solid ${colors.cardBorder}`,
          display: "flex",
          flexDirection: "column",
          padding: "20px 16px",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 10, padding: "4px 6px 20px" }}>
          <div
            style={{
              width: 30,
              height: 30,
              borderRadius: 9,
              background: theme.accent,
              display: "grid",
              placeItems: "center",
              color: "#fff",
              fontWeight: 800,
              fontSize: 14,
            }}
          >
            K
          </div>
          <span style={{ fontWeight: 800, fontSize: 16, letterSpacing: "-.02em" }}>KPN</span>
          <span
            style={{
              marginLeft: "auto",
              fontSize: 10,
              fontWeight: 600,
              color: colors.textMuted,
              border: `1px solid ${colors.cardBorder}`,
              borderRadius: radii.pill,
              padding: "2px 8px",
            }}
          >
            Network
          </span>
        </div>

        <button
          type="button"
          title="Switching shows comes later"
          style={{
            display: "flex",
            alignItems: "center",
            gap: 10,
            width: "100%",
            background: "#F7F6F3",
            border: `1px solid ${colors.cardBorder}`,
            borderRadius: radii.controlLg,
            padding: "9px 11px",
            cursor: "default",
            textAlign: "left",
            fontFamily: "inherit",
          }}
        >
          <div style={{ width: 26, height: 26, borderRadius: 7, background: "linear-gradient(135deg,#191714,#3A3733)", flex: "none" }} />
          <div style={{ lineHeight: 1.15, minWidth: 0 }}>
            <div style={{ fontSize: 12.5, fontWeight: 700, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
              The ONE Thing Podcast
            </div>
            <div style={{ fontSize: 10.5, color: colors.textMuted }}>Switch show</div>
          </div>
          <span style={{ marginLeft: "auto", color: colors.textMuted, fontSize: 12 }}>⌄</span>
        </button>

        <nav style={{ display: "flex", flexDirection: "column", gap: 3, marginTop: 18 }}>
          {NAV.map((item) => (
            <NavItem key={item.id} item={item} active={item.id === active} />
          ))}
        </nav>

        <div style={{ marginTop: "auto", borderTop: `1px solid ${colors.hairline}`, paddingTop: 14 }}>
          <div
            style={{
              fontSize: 10,
              fontWeight: 700,
              letterSpacing: ".06em",
              color: colors.textFaint,
              textTransform: "uppercase",
              marginBottom: 9,
              padding: "0 4px",
            }}
          >
            Connected sources
          </div>
          <div style={{ display: "flex", flexDirection: "column", gap: 7, padding: "0 4px" }}>
            {connectedSources.map((s) => (
              <div key={s.key} style={{ display: "flex", alignItems: "center", gap: 9, fontSize: 12, color: colors.textSecondary }}>
                <span style={{ width: 8, height: 8, borderRadius: 3, background: s.color }} />
                {s.name}
                <span style={{ marginLeft: "auto", fontSize: 10, color: s.statusColor, fontWeight: 600 }}>{s.statusLabel}</span>
              </div>
            ))}
          </div>
          <div style={{ fontSize: 10, color: colors.textFaint, marginTop: 10, padding: "0 4px", lineHeight: 1.5 }}>
            Apple Podcasts listening is counted inside Megaphone downloads.
          </div>
        </div>
      </aside>

      <main className="scz" style={{ flex: 1, overflowY: "auto", padding: "22px 30px 60px" }}>
        {children}
      </main>
    </div>
  );
}
