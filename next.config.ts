import path from "node:path";
import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Local-first app served on Gus's Mac (ADR-1).
  //
  // better-sqlite3 is a native module — leave it external instead of letting
  // Next trace/bundle it (its .node binary can't be bundled anyway).
  serverExternalPackages: ["better-sqlite3"],
  // Pin file tracing to THIS repo. lib/db/client.ts resolves the repo root at
  // module top-level, which otherwise makes Next's tracer think the whole
  // parent directory tree is part of the app (build warning, bundle bloat).
  outputFileTracingRoot: path.join(__dirname),
};

export default nextConfig;
