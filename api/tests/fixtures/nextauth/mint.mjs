// Session cookies made by next-auth itself, and next-auth's own verdict on each, for the API's session check
// (spot_api.web.session). Run it from the website's folder, after its own install, with the Node of `.nvmrc`:
//
//     cd frontend && pnpm install --frozen-lockfile
//     node ../api/tests/fixtures/nextauth/mint.mjs > ../api/tests/fixtures/nextauth/tokens.json
//
// Everything comes from the website's own packages: the tokens from next-auth's `encode` (and, for the tokens
// next-auth would never make, from the `jose` and `@panva/hkdf` next-auth itself loads), the cookie header read by
// Next's own cookie parser (the one behind `cookies()` of `next/headers`), and the verdict from next-auth's
// `AuthHandler` with the `session` action, which is what `getServerSession(authOptions)` calls in a route. The
// options are the website's (`src/lib/auth.ts`): JWT sessions, NEXTAUTH_SECRET (else AUTH_SECRET), and the `jwt`
// callback that gives a user without a name the email as name. Times are made by replacing `Date`, so each case
// carries the time it is judged at (`now`, ms) and the API's test judges it at the same time.

import { createCipheriv, randomBytes } from "node:crypto";
import { createRequire } from "node:module";
import path from "node:path";

const fromSite = createRequire(path.join(process.cwd(), "package.json"));
const nextAuthDir = path.dirname(path.dirname(fromSite.resolve("next-auth/jwt")));
const fromNextAuth = createRequire(path.join(nextAuthDir, "package.json"));
const { encode } = fromSite("next-auth/jwt");
// `next-auth/core` is not in the package's exports: loaded by its path (getServerSession calls it the same way)
const { AuthHandler } = fromNextAuth("./core/index.js");
const { RequestCookies } = fromSite("next/dist/compiled/@edge-runtime/cookies");
const jose = fromNextAuth("jose");
const hkdf = fromNextAuth("@panva/hkdf").default;

const SECRET = "fixture-only-secret-of-the-session-test-0123456789";
const WRONG_SECRET = "fixture-only-another-secret-9876543210";
const PLAIN = "next-auth.session-token";
const SECURE = "__Secure-next-auth.session-token";
const HTTP_SITE = "http://localhost:3000";
const HTTPS_SITE = "https://spot.example.org";
const T0 = Date.UTC(2026, 11, 16, 12, 0, 0); // the minting time of every short-lived token
const LONG = 20 * 365 * 24 * 3600; // the long-lived tokens, for the HTTP tests that run at the real time

// --- a clock that next-auth, jose and the cookie code all read ---
const RealDate = Date;
let frozen = null;
class FrozenDate extends RealDate {
  constructor(...args) {
    if (args.length === 0 && frozen !== null) super(frozen);
    else super(...args);
  }
  static now() {
    return frozen !== null ? frozen : RealDate.now();
  }
}
globalThis.Date = FrozenDate;
const at = async (ms, work) => {
  const before = frozen;
  frozen = ms;
  try {
    return await work();
  } finally {
    frozen = before;
  }
};

// the website's callbacks (src/lib/auth.ts)
const callbacks = {
  jwt: ({ token }) => {
    token.name ??= token.email;
    return token;
  },
};

const quiet = { error() {}, warn() {}, debug() {} };

/** next-auth's verdict: what getServerSession(authOptions) returns for this cookie header in a route. */
const verdict = async ({ cookie, env, headers = {}, now }) => {
  const saved = {};
  for (const key of ["NEXTAUTH_URL", "NEXTAUTH_SECRET", "AUTH_SECRET", "NODE_ENV", "VERCEL", "AUTH_TRUST_HOST"]) {
    saved[key] = process.env[key];
    delete process.env[key];
  }
  Object.assign(process.env, { NODE_ENV: "production" }, env);
  try {
    return await at(now, async () => {
      // as next/headers: cookies() over the request's headers, then getServerSession's own steps
      const requestHeaders = new Headers({ ...headers, ...(cookie !== undefined ? { cookie } : {}) });
      const cookies = Object.fromEntries(new RequestCookies(requestHeaders).getAll().map((c) => [c.name, c.value]));
      const options = { secret: process.env.NEXTAUTH_SECRET, session: { strategy: "jwt" }, callbacks, logger: quiet, providers: [] };
      options.secret ??= process.env.NEXTAUTH_SECRET ?? process.env.AUTH_SECRET;
      const answer = await AuthHandler({
        options,
        req: { action: "session", method: "GET", cookies, headers: Object.fromEntries(requestHeaders) },
      });
      const { body, status = 200 } = answer;
      if (body && typeof body !== "string" && Object.keys(body).length) {
        if (status !== 200) return { error: body.message ?? true };
        const { expires, ...session } = body;
        return { session };
      }
      return { session: null };
    });
  } finally {
    for (const [key, value] of Object.entries(saved)) {
      if (value === undefined) delete process.env[key];
      else process.env[key] = value;
    }
  }
};

const mint = (token, { secret = SECRET, maxAge = 30 * 24 * 3600, now = T0 } = {}) =>
  at(now, () => encode({ token, secret, maxAge }));

const v4Key = (secret = SECRET) => hkdf("sha256", secret, "", "NextAuth.js Generated Encryption Key", 32);
const b64 = (text) => Buffer.from(text).toString("base64url");

/** A token next-auth would not make: its own claims and header, encrypted with jose. */
const raw = async ({ payload, header, key }) =>
  new jose.CompactEncrypt(new TextEncoder().encode(typeof payload === "string" ? payload : JSON.stringify(payload)))
    .setProtectedHeader(header)
    .encrypt(key ?? (await v4Key()));

/** The same by hand (node:crypto), for a header jose refuses to write (an unknown `crit`). */
const rawGcm = async ({ payload, header }) => {
  const protectedHeader = b64(JSON.stringify(header));
  const iv = randomBytes(12);
  const cipher = createCipheriv("aes-256-gcm", await v4Key(), iv);
  cipher.setAAD(Buffer.from(protectedHeader, "ascii"));
  const ciphertext = Buffer.concat([cipher.update(JSON.stringify(payload)), cipher.final()]);
  return [protectedHeader, "", iv.toString("base64url"), ciphertext.toString("base64url"), cipher.getAuthTag().toString("base64url")].join(".");
};

const flip = (token, part) => {
  const parts = token.split(".");
  const s = parts[part];
  const i = Math.floor(s.length / 2);
  parts[part] = s.slice(0, i) + (s[i] === "A" ? "B" : "A") + s.slice(i + 1);
  return parts.join(".");
};

const ANN = { name: "Ann", email: "ann@example.org", sub: "ann" };
const cases = [];
const add = async (c) => {
  const env = c.env ?? { NEXTAUTH_URL: HTTP_SITE, NEXTAUTH_SECRET: SECRET };
  const now = c.now ?? T0 + 1000;
  const expected = await verdict({ cookie: c.cookie, env, headers: c.headers, now });
  cases.push({ api: "same", ...c, env, now, expected });
};

// --- who: the claims a sign-in gives ---
const credentialsUser = await mint({ name: "ann", email: "ann", sub: "ann" }); // a shared account (CREDENTIALS)
const emailUser = await mint({ name: null, email: "bob@example.org", picture: null, sub: "6750a1b2c3d4e5f6a7b8c9d0" }); // an email code
const valid = await mint(ANN);
await add({ id: "credentials-user", why: "a shared account's token", cookie: `${PLAIN}=${credentialsUser}` });
await add({ id: "email-user", why: "an email sign-in: no name, the email becomes the name", cookie: `${PLAIN}=${emailUser}` });
await add({ id: "valid-plain", why: "the plain cookie on an http site", cookie: `${PLAIN}=${valid}` });
await add({ id: "empty-name", why: "an empty name stays empty (?? keeps it)", cookie: `${PLAIN}=${await mint({ name: "", email: "e@example.org" })}` });
await add({ id: "no-account", why: "no name and no email: a session without a user", cookie: `${PLAIN}=${await mint({ sub: "x" })}` });
await add({ id: "picture", why: "the picture becomes the image", cookie: `${PLAIN}=${await mint({ ...ANN, picture: "https://example.org/a.png" })}` });
await add({ id: "other-cookies", why: "other cookies around it (the gate's, next-auth's csrf)", cookie: `spot_gate=abc; next-auth.csrf-token=x%7Cy; ${PLAIN}=${valid}; next-auth.callback-url=http%3A%2F%2Flocalhost%3A3000` });

// --- the cookie's name ---
const validSecure = await mint(ANN);
const https = { NEXTAUTH_URL: HTTPS_SITE, NEXTAUTH_SECRET: SECRET };
await add({ id: "valid-secure", why: "the __Secure- cookie on an https site", env: https, cookie: `${SECURE}=${validSecure}` });
await add({ id: "secure-name-on-http-site", why: "an http site reads only the plain name", cookie: `${SECURE}=${valid}` });
await add({ id: "plain-name-on-https-site", why: "an https site reads only the __Secure- name", env: https, cookie: `${PLAIN}=${validSecure}` });
await add({ id: "both-names-on-https-site", why: "both names: the https site reads the __Secure- one", env: https, cookie: `${PLAIN}=junk; ${SECURE}=${validSecure}` });
await add({ id: "site-without-scheme", why: "NEXTAUTH_URL without a scheme counts as https", env: { NEXTAUTH_URL: "spot.example.org", NEXTAUTH_SECRET: SECRET }, cookie: `${SECURE}=${validSecure}` });
await add({ id: "no-site", why: "no NEXTAUTH_URL: the plain name", env: { NEXTAUTH_SECRET: SECRET }, cookie: `${PLAIN}=${valid}` });
await add({ id: "no-site-secure-name", why: "no NEXTAUTH_URL: the __Secure- name is not read", env: { NEXTAUTH_SECRET: SECRET }, cookie: `${SECURE}=${valid}` });
await add({ id: "wrong-name", why: "a name next-auth does not read", cookie: `next-auth.session=${valid}` });
await add({ id: "name-with-suffix", why: "a name that starts with the cookie's name is read as a chunk", cookie: `${PLAIN}X=${valid}` });
await add({ id: "duplicate-name-last-wins", why: "the same name twice: the last one", cookie: `${PLAIN}=junk; ${PLAIN}=${valid}` });
await add({ id: "duplicate-name-last-bad", why: "the same name twice, the last one bad", cookie: `${PLAIN}=${valid}; ${PLAIN}=junk` });
await add({ id: "percent-encoded", why: "the value is percent-decoded first", cookie: `${PLAIN}=${valid.replaceAll(".", "%2E")}` });
await add({ id: "bad-percent-encoding", why: "a value that does not percent-decode is dropped", cookie: `${PLAIN}=${valid}%zz` });
await add({ id: "bearer-header", why: "an Authorization header is never read by getServerSession", headers: { authorization: `Bearer ${valid}` } });
await add({ id: "no-cookie", why: "no cookie at all" });

// --- chunks ---
const big = await mint({ ...ANN, padding: "p".repeat(6000) });
const chunks = [];
for (let i = 0; i * 3933 < big.length; i++) chunks.push(big.slice(i * 3933, (i + 1) * 3933));
const chunked = (names) => names.map((i) => `${PLAIN}.${i}=${chunks[i]}`).join("; ");
await add({ id: "chunked", why: "a token over 4 kB in chunks .0, .1", cookie: chunked([...chunks.keys()]) });
await add({ id: "chunked-out-of-order", why: "the chunks in another order in the header", cookie: chunked([...chunks.keys()].reverse()) });
await add({ id: "chunk-missing", why: "the last chunk missing", cookie: chunked([...chunks.keys()].slice(0, -1)) });
await add({ id: "chunks-secure", why: "chunks of the __Secure- cookie", env: https, cookie: [...chunks.keys()].map((i) => `${SECURE}.${i}=${chunks[i]}`).join("; ") });
await add({ id: "whole-big-token", why: "a big token in one cookie", cookie: `${PLAIN}=${big}` });

// --- time ---
const short = await mint(ANN, { maxAge: 60 }); // exp = T0 + 60 s (T0 is a whole second)
for (const [id, offset, why] of [
  ["before-expiry", 59, "a second before it expires"],
  ["at-expiry", 60, "at its expiry: within the 15 s tolerance"],
  ["skew-14s", 74, "14 s after its expiry: still within the tolerance"],
  ["skew-15s", 75, "15 s after its expiry: out"],
  ["expired-long-ago", 3600 * 24, "a day after its expiry"],
]) {
  await add({ id, why, cookie: `${PLAIN}=${short}`, now: T0 + offset * 1000 });
}
await add({ id: "expired-at-mint", why: "minted already expired (maxAge -3600)", cookie: `${PLAIN}=${await mint(ANN, { maxAge: -3600 })}` });
const nbfKey = await v4Key();
const iat = Math.floor(T0 / 1000);
await add({ id: "nbf-in-future", why: "not before 100 s from now", cookie: `${PLAIN}=${await raw({ payload: { ...ANN, iat, exp: iat + 3600, nbf: iat + 100 }, header: { alg: "dir", enc: "A256GCM" }, key: nbfKey })}`, now: T0 });
await add({ id: "nbf-within-skew", why: "not before 10 s from now: within the tolerance", cookie: `${PLAIN}=${await raw({ payload: { ...ANN, iat, exp: iat + 3600, nbf: iat + 10 }, header: { alg: "dir", enc: "A256GCM" }, key: nbfKey })}`, now: T0 });
await add({ id: "exp-not-a-number", why: "exp as text", cookie: `${PLAIN}=${await raw({ payload: { ...ANN, exp: String(iat + 3600) }, header: { alg: "dir", enc: "A256GCM" } })}`, now: T0 });
await add({ id: "iat-not-a-number", why: "iat as text", cookie: `${PLAIN}=${await raw({ payload: { ...ANN, iat: "now", exp: iat + 3600 }, header: { alg: "dir", enc: "A256GCM" } })}`, now: T0 });
await add({ id: "no-exp", why: "no exp at all: jose does not ask for one", cookie: `${PLAIN}=${await raw({ payload: { ...ANN }, header: { alg: "dir", enc: "A256GCM" } })}`, now: T0 });

// --- the secret ---
await add({ id: "wrong-secret", why: "made with another secret", cookie: `${PLAIN}=${await mint(ANN, { secret: WRONG_SECRET })}` });
await add({ id: "auth-secret", why: "no NEXTAUTH_SECRET: AUTH_SECRET is the secret", env: { NEXTAUTH_URL: HTTP_SITE, AUTH_SECRET: SECRET }, cookie: `${PLAIN}=${valid}` });
await add({ id: "nextauth-secret-wins", why: "both set: NEXTAUTH_SECRET", env: { NEXTAUTH_URL: HTTP_SITE, NEXTAUTH_SECRET: SECRET, AUTH_SECRET: WRONG_SECRET }, cookie: `${PLAIN}=${valid}` });
await add({ id: "no-secret", why: "no secret at all: a configuration error (the route fails)", env: { NEXTAUTH_URL: HTTP_SITE }, cookie: `${PLAIN}=${valid}` });
await add({ id: "empty-secret", why: "NEXTAUTH_SECRET set to nothing: no secret (AUTH_SECRET is not read then)", env: { NEXTAUTH_URL: HTTP_SITE, NEXTAUTH_SECRET: "", AUTH_SECRET: SECRET }, cookie: `${PLAIN}=${valid}` });
await add({ id: "no-secret-no-cookie", why: "no secret and no cookie: no session, no error", env: { NEXTAUTH_URL: HTTP_SITE } });

// --- tampered and forged ---
await add({ id: "tampered-ciphertext", why: "one character of the ciphertext changed", cookie: `${PLAIN}=${flip(valid, 3)}` });
await add({ id: "tampered-tag", why: "one character of the tag changed", cookie: `${PLAIN}=${flip(valid, 4)}` });
await add({ id: "tampered-iv", why: "one character of the iv changed", cookie: `${PLAIN}=${flip(valid, 2)}` });
await add({ id: "tampered-header", why: "the protected header rewritten (it is the AAD)", cookie: `${PLAIN}=${[b64(JSON.stringify({ enc: "A256GCM", alg: "dir" })), ...valid.split(".").slice(1)].join(".")}` });
await add({ id: "truncated", why: "the last part cut off", cookie: `${PLAIN}=${valid.split(".").slice(0, 4).join(".")}` });
await add({ id: "extra-part", why: "a sixth part", cookie: `${PLAIN}=${valid}.AAAA` });
await add({ id: "garbage", why: "not a token", cookie: `${PLAIN}=hello` });
await add({ id: "empty-value", why: "an empty value", cookie: `${PLAIN}=` });
await add({ id: "alg-none-jws", why: "an unsigned JWT (alg none)", cookie: `${PLAIN}=${b64(JSON.stringify({ alg: "none", typ: "JWT" }))}.${b64(JSON.stringify({ ...ANN, exp: iat + 3600 }))}.` });
await add({ id: "alg-none-jwe", why: "a JWE header with alg none", cookie: `${PLAIN}=${b64(JSON.stringify({ alg: "none", enc: "A256GCM" }))}..${b64("123456789012")}.${b64(JSON.stringify(ANN))}.${b64("0123456789abcdef")}` });
await add({ id: "hs256-jws", why: "a JWT signed with HS256 and the secret (not encrypted)", cookie: `${PLAIN}=${await new jose.SignJWT({ ...ANN }).setProtectedHeader({ alg: "HS256" }).setExpirationTime(iat + 3600).sign(new TextEncoder().encode(SECRET))}`, now: T0 });
await add({ id: "encrypted-key-present", why: "dir with an encrypted key part", cookie: `${PLAIN}=${valid.split(".").map((p, i) => (i === 1 ? "AAAA" : p)).join(".")}` });
await add({ id: "not-an-object", why: "the claims are a JSON array", cookie: `${PLAIN}=${await raw({ payload: "[1,2]", header: { alg: "dir", enc: "A256GCM" } })}`, now: T0 });
await add({ id: "not-json", why: "the claims are not JSON", cookie: `${PLAIN}=${await raw({ payload: "hello", header: { alg: "dir", enc: "A256GCM" } })}`, now: T0 });
await add({ id: "crit-header", why: "a crit header next-auth does not know", cookie: `${PLAIN}=${await rawGcm({ payload: { ...ANN, exp: iat + 3600 }, header: { alg: "dir", enc: "A256GCM", crit: ["x"], x: 1 } })}`, now: T0 });
await add({ id: "replicated-sub-mismatch", why: "a sub in the header that differs from the claims", cookie: `${PLAIN}=${await raw({ payload: { ...ANN, exp: iat + 3600 }, header: { alg: "dir", enc: "A256GCM", sub: "someone-else" } })}`, now: T0 });

// Auth.js v5's scheme (the salt is the cookie's name, A256CBC-HS512, a 64-byte key): next-auth 4 does not read it.
const v5Key = await hkdf("sha256", SECRET, PLAIN, `Auth.js Generated Encryption Key (${PLAIN})`, 64);
const v5 = await new jose.EncryptJWT({ ...ANN }).setProtectedHeader({ alg: "dir", enc: "A256CBC-HS512", kid: "x" }).setIssuedAt(iat).setExpirationTime(iat + 3600).encrypt(v5Key);
await add({ id: "authjs-v5-token", why: "a token in Auth.js v5's scheme", cookie: `${PLAIN}=${v5}`, now: T0 });
await add({ id: "a256cbc-hs512-v4-key", why: "A256CBC-HS512 with next-auth 4's 32-byte key: the key does not fit", cookie: `${PLAIN}=${await raw({ payload: { ...ANN, exp: iat + 3600 }, header: { alg: "dir", enc: "A256CBC-HS512" }, key: new Uint8Array([...(await v4Key()), ...(await v4Key())]) })}`, now: T0 });

// Tokens only the holder of the secret can make, which next-auth never makes but jose reads. The API reads only what
// next-auth makes (dir, A256GCM, no compression), so it refuses these: narrower on purpose, never wider.
await add({ id: "a128cbc-hs256", api: "refuses", why: "dir with A128CBC-HS256 (32-byte key): jose reads it", cookie: `${PLAIN}=${await raw({ payload: { ...ANN, exp: iat + 3600 }, header: { alg: "dir", enc: "A128CBC-HS256" } })}`, now: T0 });
await add({ id: "a256kw", api: "refuses", why: "the key wrapped with A256KW: jose reads it", cookie: `${PLAIN}=${await raw({ payload: { ...ANN, exp: iat + 3600 }, header: { alg: "A256KW", enc: "A256GCM" } })}`, now: T0 });
await add({ id: "zip-def", api: "refuses", why: "compressed (zip DEF): jose reads it", cookie: `${PLAIN}=${await raw({ payload: { ...ANN, exp: iat + 3600 }, header: { alg: "dir", enc: "A256GCM", zip: "DEF" } })}`, now: T0 });

// --- long-lived tokens for the HTTP tests (valid until 20 years after they were made) ---
const long = {};
for (const [id, claims] of Object.entries({
  ann: ANN,
  bob: { name: null, email: "bob@example.org", sub: "bob" },
  dw: { name: "Dee", email: "dee@dw.com", sub: "dee" },
  noaccount: { sub: "nobody" },
})) {
  long[id] = { plain: await encode({ token: { ...claims }, secret: SECRET, maxAge: LONG }) };
}
long.ann.wrongSecret = await encode({ token: { ...ANN }, secret: WRONG_SECRET, maxAge: LONG });
long.ann.expired = await encode({ token: { ...ANN }, secret: SECRET, maxAge: -3600 });

const versions = {
  nextAuth: fromNextAuth("./package.json").version,
  jose: fromNextAuth("jose/package.json").version,
  next: fromSite("next/package.json").version,
  node: process.version,
};
process.stdout.write(
  JSON.stringify({ made_by: versions, secret: SECRET, wrong_secret: WRONG_SECRET, minted_at: T0, cases, long }, null, 1) + "\n"
);
