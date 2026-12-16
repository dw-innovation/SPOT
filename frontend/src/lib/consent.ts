// The user's agreement to store what they type (the logging decision of
// 27 Nov 2026). Shared by the browser and the server.
//
// With the agreement every record keeps the prompt and the search; without it
// a request is recorded without text. The answer is kept per user on the
// server (`consents`, by user id) and sent to the NLP and the chat API with
// every request in CONSENT_HEADER ("yes" or "no"; no header means no).
//
// PLACEHOLDER WORDING: the texts below are drafts for the team's and legal
// review, not final. Bump CONSENT_VERSION whenever the wording changes; every
// record stores the version the user answered.

// draft-2026-12-14 adds the photo-objects clause below
// (the question today says "what you type", which does not cover a photo's recognised objects).
export const CONSENT_VERSION = "draft-2026-12-14";

export const CONSENT_HEADER = "X-Spot-Log-Consent";
/** The version of the wording the user agreed to, sent with "yes" (the NLP stores it). */
export const CONSENT_VERSION_HEADER = "X-Spot-Log-Consent-Version";

/** The header's value for an answer: anything but an agreement is "no". */
export const consentHeaderValue = (agreed: boolean | null | undefined) =>
  agreed === true ? "yes" : "no";

/** Both headers for an answer: the version only with an agreement. */
export const consentHeaders = (
  consent: { agreed?: boolean | null; version?: string | null } | null | undefined
): Record<string, string> => ({
  [CONSENT_HEADER]: consentHeaderValue(consent?.agreed),
  ...(consent?.agreed === true && consent.version ? { [CONSENT_VERSION_HEADER]: consent.version } : {}),
});

export const CONSENT_TEXT = {
  question: "May SPOT store what you type?",
  explanation:
    "If you agree, SPOT stores your messages and the searches made from them with your pseudonymous user id, to analyse mistakes and missing functionality, improve SPOT over time, and build test cases that keep it safe, and, for photos, the list of things SPOT recognised in them (never the photo itself). It is not used to train the language model, and never was. Messages that suggest a risk to your health are never stored as text, even if you agree: SPOT keeps only a short note that one was flagged and why. If you do not agree, SPOT still works the same, and only records that a request was made (time, duration, errors), without its text. You can change your answer at any time in the menu.",
  agree: "Yes, store what I type",
  decline: "No, do not store it",
  placeholderNote: "Draft wording, pending legal review.",
  wordingChanged: "The wording of this question has changed since you agreed. Please answer again.",
  feedbackNeedsConsent:
    "Comments are stored only if you allow storing what you type (in the menu). Your thumbs vote is kept without your search.",
  storedOn: "Storing what you type: on",
  storedOff: "Storing what you type: off",
} as const;

// The note under the chat's input (safeguards P1; the EU AI Act's transparency duty, Art. 50), short and
// permanent: one small line under every input box of the search and the chat, also before sign-in. DRAFT wording
// for the team's and the DPO's review. The link opens the chat assistant's draft page (lib/const/strings/info.ts);
// the footer links it as well, with the usage rules and the privacy page (the note's own "How it works" link
// and its box at the top of the page were too much).
export const AI_NOTE_TEXT = {
  lead: "AI assistant: it can make mistakes. Check the search before you rely on it.",
  link: { label: "About the chat assistant", page: "howitworks" },
} as const;

// The help card's "flagged by mistake?" button: a message declined as self-harm is
// never stored as text; the user may send that one message to the team, by pressing the button.
export const FLAG_TEXT = {
  ask: "Flagged by mistake?",
  explain:
    "SPOT does not store messages like this one. If you think it was flagged by mistake, you can send this one message to the SPOT team so they can fix the rule. Nothing is sent unless you press the button.",
  send: "Send this message",
  cancel: "Cancel",
  sent: "Thank you, the message was sent to the SPOT team.",
  failed: "The message could not be sent. Nothing was stored.",
  draft: "Draft wording, pending review.",
} as const;
