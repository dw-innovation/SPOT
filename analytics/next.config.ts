import type { NextConfig } from "next";

// ANALYTICS_BASE_PATH (build time, e.g. "/analytics"): serve the dashboard under a path, so one address can hold it
// next to another app. Unset = at the root, as before. NEXT_OUTPUT=standalone builds a self-contained server for a
// container image; unset builds as before.
const basePath = (process.env.ANALYTICS_BASE_PATH ?? "").trim().replace(/\/+$/, "");
if (basePath && !/^\/[A-Za-z0-9._~\-\/]+$/.test(basePath)) {
  throw new Error(`ANALYTICS_BASE_PATH must be a path such as /analytics, not "${basePath}"`);
}

const nextConfig: NextConfig = {
  ...(basePath ? { basePath } : {}),
  ...(process.env.NEXT_OUTPUT === "standalone" ? { output: "standalone" as const } : {}),
};

export default nextConfig;
