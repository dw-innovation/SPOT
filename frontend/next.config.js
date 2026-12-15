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

/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: false,
  // NEXT_OUTPUT=standalone builds a self-contained server (.next/standalone) for a container image;
  // unset (the default) builds as before.
  output: process.env.NEXT_OUTPUT === "standalone" ? "standalone" : undefined,
  async headers() {
    return [{ source: "/:path*", headers: SECURITY_HEADERS }];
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
