import { readFileSync } from "node:fs";
import path from "node:path";

import { describe, expect, it } from "vitest";

import { firstAnswerStep } from "@/lib/chat";
import { countryFromLanguage, helpCardFor, safeHelpUrl, telLink } from "@/lib/helpCard";

const source = (file: string) => readFileSync(path.join(__dirname, "..", "..", "src", file), "utf8");

describe("a declined message shows its help link and numbers", () => {
  it("reads the country from the browser's language, only when it names one", () => {
    expect(countryFromLanguage("en-DE")).toBe("DE");
    expect(countryFromLanguage("de-de")).toBe("DE");
    expect(countryFromLanguage("zh-Hant-TW")).toBe("TW");
    expect(countryFromLanguage("de")).toBeUndefined();
    expect(countryFromLanguage("es-419")).toBeUndefined();
    expect(countryFromLanguage("")).toBeUndefined();
    expect(countryFromLanguage(undefined)).toBeUndefined();
  });

  it("makes tap-to-call links without spaces, and none from text that is no number", () => {
    expect(telLink("0800 111 0 111")).toBe("tel:08001110111");
    expect(telLink("+49 (0) 800-111")).toBe("tel:+490800111");
    expect(telLink("112")).toBe("tel:112");
    expect(telLink("call us")).toBeNull();
    expect(telLink("javascript:alert(1)")).toBeNull();
  });

  it("renders only an https help link", () => {
    expect(safeHelpUrl("https://findahelpline.com/countries/de")).toBe("https://findahelpline.com/countries/de");
    expect(safeHelpUrl("http://findahelpline.com")).toBeNull();
    expect(safeHelpUrl("javascript:alert(1)")).toBeNull();
    expect(safeHelpUrl(null)).toBeNull();
  });

  it("shows a help card for self-harm, a closed notice for a harmful purpose, nothing for off-topic", () => {
    const card = helpCardFor({
      category: "self_harm",
      locked: true,
      url: "https://findahelpline.com/countries/de",
      helplines: [
        { name: "TelefonSeelsorge", phone: "0800 111 0 111", note: "free" },
        { name: "Emergency services", phone: "112" },
      ],
    });
    expect(card).toEqual({
      kind: "support",
      url: "https://findahelpline.com/countries/de",
      helplines: [
        { name: "TelefonSeelsorge", phone: "0800 111 0 111", note: "free", href: "tel:08001110111" },
        { name: "Emergency services", phone: "112", href: "tel:112" },
      ],
    });
    expect(helpCardFor({ category: "self_harm", locked: true, url: null })).toMatchObject({
      kind: "support",
      url: null,
      helplines: [],
    });
    expect(helpCardFor({ category: "violence", locked: true, url: null })).toMatchObject({ kind: "closed" });
    expect(helpCardFor({ category: "off_topic", locked: false })).toEqual({ kind: "none" });
    expect(helpCardFor(null)).toEqual({ kind: "none" });
  });

  it("the chat panel renders the card and sends the country with every message", () => {
    expect(source("components/QueryPanel/ChatPanel.tsx")).toMatch(/<HelpCardView refusal=\{refusal\}/);
    expect(source("lib/apiServices.ts").match(/country: browserCountry\(\)/g)).toHaveLength(2);
  });
});

describe("RM pkg5: a declined first message never reaches the search steps", () => {
  it("stops at the reply even when the declined answer carries a search", () => {
    const refusal = { category: "violence", locked: true };
    expect(firstAnswerStep({ imr: { nodes: [{ id: 0 }] }, history: [], refusal })).toBe("chatOnly");
    expect(firstAnswerStep({ imr: { nodes: [] }, history: [], refusal })).toBe("chatOnly");
    expect(firstAnswerStep({ imr: { nodes: [{ id: 0 }] }, history: [], refusal: null })).toBe("search");
  });
});

describe("replies are plain text in a live region", () => {
  const panel = source("components/QueryPanel/ChatPanel.tsx");

  it("renders no Markdown or HTML in the chat (a link in a reply is not clickable)", () => {
    expect(panel).not.toMatch(/react-markdown/);
    expect(panel).not.toMatch(/dangerouslySetInnerHTML/);
    expect(panel).not.toMatch(/ReactMarkdown/);
  });

  it("puts the conversation in a polite log region a screen reader reads out", () => {
    expect(panel).toMatch(/role="log"/);
    expect(panel).toMatch(/aria-live="polite"/);
    expect(panel).toMatch(/role="alert"/);
  });

  it("opens the feedback panel on keyboard focus, not only on hover", () => {
    expect(source("components/FeedbackButton/FeedbackButton.tsx")).toMatch(/onFocus=\{\(\) => setHover\(true\)\}/);
  });
});

describe("the AI note is permanent, under every input box, before the first message too", () => {
  it("is one small line under each input box (signed in or not), no longer a box at the top of the page", () => {
    expect(source("components/Interface/Interface.tsx")).not.toMatch(/AiNote/);
    for (const file of [
      "components/QueryPanel/PromptInput.tsx",
      "components/QueryPanel/ChatPanel.tsx",
      "components/InputStepper/NaturalLanguageInputStep/NaturalLanguageInputStep.tsx",
    ]) {
      expect(source(file)).toMatch(/<\/form>\s*<AiNote \/>|<AiNote \/>\s*<\/form>/);
    }
    expect(source("components/Consent/ConsentGate.tsx")).not.toMatch(/AiNotice/);
    expect(source("components/QueryPanel/PromptInput.tsx")).not.toMatch(/AiNotice/);
    expect(source("components/QueryPanel/ChatPanel.tsx")).not.toMatch(/AiNotice/);
    expect(source("lib/consent.ts")).toMatch(/DRAFT wording/);
  });
});
