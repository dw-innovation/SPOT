import { createRequire } from "node:module";

import { describe, expect, it } from "vitest";

const require = createRequire(import.meta.url);

// The website's server routes that moved into the one API: Next forwards /api/* except next-auth's /api/auth/* to
// it (next.config.js), as a fallback, so a route the website still has answers first. Matched with Next's own
// matcher, the one its router uses for rewrites.
const { getPathMatch } = require("next/dist/shared/lib/router/utils/path-match");

const load = (env: Record<string, string | undefined>) => {
  const saved = process.env.SPOT_API_URL;
  if (env.SPOT_API_URL === undefined) delete process.env.SPOT_API_URL;
  else process.env.SPOT_API_URL = env.SPOT_API_URL;
  const file = require.resolve("../../next.config.js");
  delete require.cache[file];
  try {
    return require(file);
  } finally {
    if (saved === undefined) delete process.env.SPOT_API_URL;
    else process.env.SPOT_API_URL = saved;
    delete require.cache[file];
  }
};

describe("/api/* goes to the one API, /api/auth/* stays with next-auth", () => {
  it("is a fallback rewrite to SPOT_API_URL", async () => {
    const rules = await load({ SPOT_API_URL: "http://api:8080/" }).rewrites();
    expect(rules.beforeFiles).toEqual([]);
    expect(rules.afterFiles).toEqual([]);
    expect(rules.fallback).toHaveLength(1);
    expect(rules.fallback[0].destination).toBe("http://api:8080/api/:path");
    const local = await load({ SPOT_API_URL: undefined }).rewrites();
    expect(local.fallback[0].destination).toBe("http://127.0.0.1:8080/api/:path");
  });

  it("waits 60 s for the API, as long as the routes ran when they were the website's (Next's default is 30 s)", () => {
    expect(load({}).experimental.proxyTimeout).toBe(60_000);
  });

  it("matches every moved route and nothing of next-auth", async () => {
    const [rule] = (await load({}).rewrites()).fallback;
    const match = getPathMatch(rule.source, { removeUnnamedParams: true, strict: true });
    for (const route of ["consent", "saveSession", "getSession", "saveFeedback", "signal", "reportFlag", "trackError"]) {
      expect(match(`/api/${route}`)).toEqual({ path: route });
    }
    expect(match("/api/authors")).toEqual({ path: "authors" });
    for (const path of ["/api/auth", "/api/auth/session", "/api/auth/csrf", "/api/auth/callback/credentials", "/api/auth/signout", "/api", "/consent"]) {
      expect(match(path)).toBe(false);
    }
  });
});
