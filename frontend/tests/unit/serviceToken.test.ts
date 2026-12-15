import { afterEach, describe, expect, it, vi } from "vitest";

import {
  mintServiceToken,
  serviceAuthEnabled,
  serviceAuthHeaders,
} from "@/lib/serviceToken.server";

const SECRET = "invented-secret-0123456789";

afterEach(() => vi.unstubAllEnvs());

describe("the service token", () => {
  // The same token the Python services' service_auth.py makes (their tests
  // read the same vector), so the two sides cannot drift apart.
  it("is the token the services read", () => {
    expect(mintServiceToken(SECRET, "frontend", "service", 300, 1800000000)).toBe(
      "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzcG90Iiwic3ViIjoiZnJvbnRlbmQiLCJzY29wZSI6InNlcnZpY2UiLCJpYXQiOjE4MDAwMDAwMDAsImV4cCI6MTgwMDAwMDMwMH0.T8jtQBt6FyMBbIdbehHYdJuTLJYuIKM1rYPfn2V1EQQ"
    );
  });

  it("refuses a short secret", () => {
    expect(() => mintServiceToken("short")).toThrow(/at least 16/);
  });

  it("signs a call with a bearer token, not the session cookie", () => {
    vi.stubEnv("SERVICE_AUTH", "on");
    vi.stubEnv("SERVICE_TOKEN_SECRET", SECRET);
    const { Authorization } = serviceAuthHeaders();
    expect(Authorization).toMatch(/^Bearer [\w-]+\.[\w-]+\.[\w-]+$/);
    const claims = JSON.parse(
      Buffer.from(Authorization.split(".")[1], "base64url").toString()
    );
    expect(claims).toMatchObject({ iss: "spot", sub: "frontend", scope: "service" });
    expect(claims.exp - claims.iat).toBe(300);
  });

  it("sends nothing when the check is off, and fails loudly without a secret", () => {
    vi.stubEnv("SERVICE_AUTH", "off");
    expect(serviceAuthEnabled()).toBe(false);
    expect(serviceAuthHeaders()).toEqual({});
    vi.stubEnv("SERVICE_AUTH", "on");
    vi.stubEnv("SERVICE_TOKEN_SECRET", "");
    expect(() => serviceAuthHeaders()).toThrow(/SERVICE_TOKEN_SECRET/);
  });
});
