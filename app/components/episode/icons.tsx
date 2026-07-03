// Inline KPI-card icons for the Episode screen (T4.4). The design draws tiny
// stroke/fill SVGs (Lucide-shaped) in each tinted tile; this renders the right
// one by key, in the card's icon color. Ported verbatim from Episode.dc.html.

export type KpiIconKey =
  | "play"
  | "download"
  | "eye"
  | "bars"
  | "users"
  | "check"
  | "clock"
  | "trend";

export function KpiIcon({ icon, color }: { icon: KpiIconKey; color: string }) {
  const size = 17;
  if (icon === "play") {
    return (
      <svg width={size} height={size} viewBox="0 0 24 24" fill={color} aria-hidden="true">
        <path d="M8 5v14l11-7z" />
      </svg>
    );
  }
  const stroke = {
    fill: "none" as const,
    stroke: color,
    strokeWidth: 2,
    strokeLinecap: "round" as const,
    strokeLinejoin: "round" as const,
  };
  switch (icon) {
    case "download":
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" {...stroke} aria-hidden="true">
          <path d="M12 3v12" />
          <path d="M7 10l5 5 5-5" />
          <path d="M4 19h16" />
        </svg>
      );
    case "eye":
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" {...stroke} aria-hidden="true">
          <path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7-10-7-10-7z" />
          <circle cx="12" cy="12" r="3" />
        </svg>
      );
    case "bars":
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" {...stroke} aria-hidden="true">
          <path d="M4 12h2M9 6v12M14 3v18M19 9v6" />
        </svg>
      );
    case "users":
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" {...stroke} aria-hidden="true">
          <circle cx="9" cy="8" r="3.2" />
          <path d="M3 20a6 6 0 0112 0" />
          <circle cx="17.5" cy="9" r="2.4" />
          <path d="M16 20a5 5 0 015-3" />
        </svg>
      );
    case "check":
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" {...stroke} strokeWidth={2.2} aria-hidden="true">
          <path d="M20 6L9 17l-5-5" />
        </svg>
      );
    case "clock":
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" {...stroke} aria-hidden="true">
          <circle cx="12" cy="12" r="9" />
          <path d="M12 7v5l3.5 2" />
        </svg>
      );
    case "trend":
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" {...stroke} aria-hidden="true">
          <path d="M3 17l6-6 4 4 8-8" />
          <path d="M17 7h4v4" />
        </svg>
      );
  }
}
