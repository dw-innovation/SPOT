// Security headers on every response. No full Content-Security-Policy
// yet: the map, Street View, Matomo and the tile servers load from many
// origins, so only framing is restricted by CSP.
const SECURITY_HEADERS = [
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
  { key: "X-Frame-Options", value: "DENY" },
  { key: "Content-Security-Policy", value: "frame-ancestors 'none'" },
  {
    key: "Permissions-Policy",
    // Everything off except geolocation for this site, which the "Near me" button uses.
    value: "camera=(), microphone=(), payment=(), usb=(), geolocation=(self)",
  },
  {
    key: "Strict-Transport-Security",
    value: "max-age=63072000; includeSubDomains",
  },
];

// The website's server routes that moved into the one SPOT API (api/, spot_api.web): Next forwards every /api/*
// path except next-auth's /api/auth/* to it, so the browser and the app keep their URLs (and send the session cookie,
// which the API reads). A `fallback` rewrite: a route the website still has itself answers first. SPOT_API_URL is read
// when the site is built (`next build`) and when `next dev` starts; unset, it is the API on this machine.
const SPOT_API_URL = (process.env.SPOT_API_URL || "http://127.0.0.1:8080").replace(/\/+$/, "");

const API_REWRITES = [{ source: "/api/:path((?!auth(?:/|$)).*)", destination: `${SPOT_API_URL}/api/:path` }];
// How long Next waits for the API's answer to a forwarded request. Its default, 30 s, would end a slow chat turn with a
// bare 500 "Internal Server Error"; the routes had 60 s (maxDuration) when they were the website's, and the API's own
// budget for a turn is 55 s.
const API_PROXY_TIMEOUT_MS = 60_000;

/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: false,
  // NEXT_OUTPUT=standalone builds a self-contained server (.next/standalone) for a container image;
  // unset (the default) builds as before.
  output: process.env.NEXT_OUTPUT === "standalone" ? "standalone" : undefined,
  async headers() {
    return [{ source: "/:path*", headers: SECURITY_HEADERS }];
  },
  experimental: { proxyTimeout: API_PROXY_TIMEOUT_MS },
  async rewrites() {
    return { beforeFiles: [], afterFiles: [], fallback: API_REWRITES };
  },
  turbopack: {
    resolveAlias: {
      // maplibre-gl >= 4 is ESM-only; the CJS require() chain in
      // react-leaflet-vector-tile-layer needs an explicit file alias.
      "maplibre-gl": "maplibre-gl/dist/maplibre-gl.mjs",
    },
  },
  webpack: (config) => {
    config.resolve.alias["maplibre-gl"] = "maplibre-gl/dist/maplibre-gl.mjs";
    return config;
  },
};

module.exports = nextConfig;
