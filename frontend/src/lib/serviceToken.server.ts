import { createHmac } from "node:crypto";

// The service token: one short-lived signed token (HS256, a standard JWT)
// goes with every call from this app's server to the NLP, chat, tag search and
// query APIs, instead of forwarding the user's session cookie, which those
// services cannot read. The secret `SERVICE_TOKEN_SECRET` is shared by all of
// them; the same format is made and read by `service_auth.py` in each of the
// Python services. `SERVICE_AUTH=off` sends none (local development).

const ISSUER = "spot";
export const MIN_SECRET_LENGTH = 16;
export const TOKEN_SECONDS = 300;

export type ServiceScope = "service" | "monitor";

const b64 = (value: Buffer | string): string =>
  Buffer.from(value).toString("base64url");

export const serviceAuthEnabled = (): boolean =>
  !["off", "false", "0", "no"].includes(
    (process.env.SERVICE_AUTH || "on").trim().toLowerCase()
  );

/** A token for `sub` valid for `ttl` seconds; throws when the secret is unusable. */
export const mintServiceToken = (
  secret: string,
  sub = "frontend",
  scope: ServiceScope = "service",
  ttl = TOKEN_SECONDS,
  now = Date.now() / 1000
): string => {
  if (secret.length < MIN_SECRET_LENGTH) {
    throw new Error(
      `SERVICE_TOKEN_SECRET must be at least ${MIN_SECRET_LENGTH} characters`
    );
  }
  const issued = Math.floor(now);
  const header = b64(JSON.stringify({ alg: "HS256", typ: "JWT" }));
  const payload = b64(
    JSON.stringify({ iss: ISSUER, sub, scope, iat: issued, exp: issued + ttl })
  );
  const signature = createHmac("sha256", secret)
    .update(`${header}.${payload}`)
    .digest("base64url");
  return `${header}.${payload}.${signature}`;
};

/**
 * The headers that sign an outgoing call: `{ Authorization: "Bearer ..." }`,
 * or nothing when the check is off. A missing or short secret with the check
 * on is an error (the call would be refused anyway), named once here.
 */
export const serviceAuthHeaders = (): Record<string, string> => {
  if (!serviceAuthEnabled()) return {};
  return {
    Authorization: `Bearer ${mintServiceToken(process.env.SERVICE_TOKEN_SECRET || "")}`,
  };
};
