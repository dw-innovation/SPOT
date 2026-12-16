import { NextRequest } from "next/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import { checkBasicAuth, sameText, splitCredentials } from "@/lib/basicAuth";
import { middleware } from "@/middleware";

const basic = (text: string) => `Basic ${btoa(text)}`;
const request = (authorization?: string) =>
  new NextRequest("https://analytics.example/", {
    headers: authorization ? { authorization } : {},
  });

describe("the dashboard is closed when its password is not set", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.restoreAllMocks();
  });

  it("answers 503, not the page, when HTTP_BASIC_AUTH is unset or not user:password", () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    for (const setting of ["", "justapassword", ":nouser", "user:"]) {
      vi.stubEnv("HTTP_BASIC_AUTH", setting);
      expect(middleware(request(basic("user:pw"))).status).toBe(503);
    }
  });

  it("lets the right user and password in, and asks again otherwise", () => {
    vi.stubEnv("HTTP_BASIC_AUTH", "team:s3cret");
    expect(middleware(request(basic("team:s3cret"))).headers.get("x-middleware-next")).toBe("1");
    const denied = middleware(request(basic("team:wrong")));
    expect(denied.status).toBe(401);
    expect(denied.headers.get("WWW-Authenticate")).toContain("Basic");
    expect(middleware(request()).status).toBe(401);
  });

  it("reads odd headers as a refusal instead of crashing", () => {
    expect(checkBasicAuth("Basic", "a:b")).toBe("denied");
    expect(checkBasicAuth("Bearer abc", "a:b")).toBe("denied");
    expect(checkBasicAuth("Basic !!!not-base64", "a:b")).toBe("denied");
    expect(checkBasicAuth(basic("nocolon"), "a:b")).toBe("denied");
  });

  it("allows a colon in the password", () => {
    expect(splitCredentials("team:pa:ss")).toEqual(["team", "pa:ss"]);
    expect(checkBasicAuth(basic("team:pa:ss"), "team:pa:ss")).toBe("ok");
    expect(checkBasicAuth(basic("team:pa"), "team:pa:ss")).toBe("denied");
  });

  it("compares texts of any length", () => {
    expect(sameText("abc", "abc")).toBe(true);
    expect(sameText("abc", "abd")).toBe(false);
    expect(sameText("abc", "abcd")).toBe(false);
    expect(sameText("", "")).toBe(true);
  });
});
