import { ChatRefusal, Helpline } from "@/types/chatQuery";

// What the chat panel shows for a declined message (see
// the chat API's API.md, "Declined messages").

/**
 * The user's country for the self-harm reply's helplines: the region part of
 * the browser's language ("en-DE" gives "DE"), or undefined ("de" alone names
 * no country). The chat API uses it for that reply only and does not log it.
 */
export const countryFromLanguage = (
  language: string | undefined | null
): string | undefined => {
  // Language, an optional 4-letter script ("zh-Hant-TW"), then the 2-letter region.
  const match = /^[a-z]{2,3}(?:-[A-Za-z]{4})?-([A-Za-z]{2})\b/.exec(language?.trim() ?? "");
  return match ? match[1].toUpperCase() : undefined;
};

/** The browser's country, when it says one (undefined on the server). */
export const browserCountry = (): string | undefined =>
  typeof navigator === "undefined" ? undefined : countryFromLanguage(navigator.language);

/** A tap-to-call link: `tel:` with the spaces and dashes removed; null when it is no phone number. */
export const telLink = (phone: string): string | null => {
  const digits = phone.replace(/[\s\-()/.]/g, "");
  // A phone number has at most 15 digits (E.164).
  return /^\+?\d{2,15}$/.test(digits) ? `tel:${digits}` : null;
};

/** Only an https link is rendered (the refusal's `url` comes from the server's own table). */
export const safeHelpUrl = (url: string | null | undefined): string | null => {
  if (!url) return null;
  try {
    const parsed = new URL(url);
    return parsed.protocol === "https:" ? parsed.toString() : null;
  } catch {
    return null;
  }
};

export type HelpCard =
  | { kind: "none" }
  | { kind: "support"; url: string | null; helplines: (Helpline & { href: string | null })[] }
  | { kind: "closed"; url: string | null };

/** How a refusal is shown: nothing extra (off_topic), a help card (self_harm) or a closed-chat notice. */
export const helpCardFor = (refusal: ChatRefusal | null | undefined): HelpCard => {
  if (!refusal || refusal.category === "off_topic") return { kind: "none" };
  const url = safeHelpUrl(refusal.url);
  if (refusal.category === "self_harm") {
    return {
      kind: "support",
      url,
      helplines: (refusal.helplines ?? []).map((line) => ({ ...line, href: telLink(line.phone) })),
    };
  }
  return refusal.locked ? { kind: "closed", url } : { kind: "none" };
};
