// HTTP Basic Auth for the whole dashboard (INF37). It shows what users typed,
// so it is closed unless HTTP_BASIC_AUTH ("user:password") is set; before,
// an unset variable left it open to anyone.

/** Splits "user:password" at the first colon (a password may hold colons). */
export const splitCredentials = (text: string): [string, string] | undefined => {
  const at = text.indexOf(":");
  return at < 0 ? undefined : [text.slice(0, at), text.slice(at + 1)];
};

/** Compares two texts in time that does not depend on where they differ. */
export const sameText = (a: string, b: string): boolean => {
  let diff = a.length ^ b.length;
  for (let i = 0; i < Math.max(a.length, b.length); i += 1) {
    diff |= (a.charCodeAt(i) || 0) ^ (b.charCodeAt(i) || 0);
  }
  return diff === 0;
};

export type AuthVerdict = "ok" | "denied" | "notConfigured";

/** The verdict for a request's Authorization header against the setting. */
export const checkBasicAuth = (
  header: string | null | undefined,
  setting: string | undefined
): AuthVerdict => {
  const expected = setting ? splitCredentials(setting) : undefined;
  if (!expected || !expected[0] || !expected[1]) return "notConfigured";
  const match = /^Basic\s+(\S+)\s*$/i.exec(header ?? "");
  if (!match) return "denied";
  let decoded: string;
  try {
    decoded = atob(match[1]);
  } catch {
    return "denied";
  }
  const given = splitCredentials(decoded);
  if (!given) return "denied";
  const userOk = sameText(given[0], expected[0]);
  const passwordOk = sameText(given[1], expected[1]);
  return userOk && passwordOk ? "ok" : "denied";
};
