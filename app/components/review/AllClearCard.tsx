// The review queue's all-clear state (T4.5): shown when nothing is waiting for a
// human decision. Pure component — the only interactive bit is a Link back to
// Overview.

import Link from "next/link";
import { colors, radii, cardStyle } from "../tokens";

export function AllClearCard() {
  return (
    <section style={{ ...cardStyle, padding: "40px 32px", textAlign: "center" }}>
      <div
        style={{
          width: 44,
          height: 44,
          borderRadius: "50%",
          background: colors.positiveBg,
          color: colors.positiveText,
          display: "grid",
          placeItems: "center",
          fontSize: 22,
          margin: "0 auto 14px",
        }}
        aria-hidden="true"
      >
        ✓
      </div>
      <h2 style={{ margin: "0 0 6px", fontSize: 16, fontWeight: 800, letterSpacing: "-.02em" }}>
        No matches waiting for review
      </h2>
      <p style={{ margin: "0 0 18px", fontSize: 13, color: colors.textMuted }}>
        Every platform episode is confidently matched. New ambiguous matches will appear here after the nightly sync.
      </p>
      <Link
        href="/"
        style={{
          display: "inline-block",
          fontSize: 12.5,
          fontWeight: 700,
          color: "#fff",
          background: colors.textPrimary,
          borderRadius: radii.control,
          padding: "9px 18px",
          textDecoration: "none",
        }}
      >
        Back to Overview
      </Link>
    </section>
  );
}
