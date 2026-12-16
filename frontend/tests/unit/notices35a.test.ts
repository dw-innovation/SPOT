import { readFileSync } from "node:fs";
import path from "node:path";

import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

// The note above the chat, the draft pages, and the minimal record of a message the
// chat declined as self-harm (decided 29 Nov 2026): never its text, a button to send it.
import AiNote, { AiNoteView } from "@/components/AiNote/AiNote";
import { AI_NOTE_TEXT, CONSENT_TEXT, FLAG_TEXT } from "@/lib/consent";
import { STRINGS } from "@/lib/const/strings/info";
import useChatStore from "@/stores/useChatStore";

const source = (file: string) => readFileSync(path.join(__dirname, "..", "..", "src", file), "utf8");

describe("35a: the note above the chat", () => {
  it("is short, links the chat assistant's page, and names the model once the chat has answered", () => {
    expect(typeof AiNote).toBe("function");
    const before = renderToStaticMarkup(React.createElement(AiNoteView, { model: null, onOpen: () => undefined }));
    expect(before).toContain("it can make mistakes");
    // One link; "How it works", the usage rules and the privacy page are in the footer
    expect(before).toContain(">About the chat assistant</a>");
    for (const label of ["How it works", "Usage rules", "Privacy"]) expect(before).not.toContain(`>${label}</a>`);
    expect(before).not.toContain("Model:");
    expect(AI_NOTE_TEXT.lead.length).toBeLessThan(90);

    expect(
      renderToStaticMarkup(React.createElement(AiNoteView, { model: "gpt-oss-120b", onOpen: () => undefined }))
    ).toContain("Model: gpt-oss-120b.");
    useChatStore.getState().setChat([], { area: { type: "bbox" }, entities: [] }, null, "gpt-oss-120b");
    expect(useChatStore.getState().model).toBe("gpt-oss-120b");
    // a later turn without the field keeps the name; a new search does not forget it
    useChatStore.getState().setChat([], { area: { type: "bbox" }, entities: [] });
    useChatStore.getState().reset();
    expect(useChatStore.getState().model).toBe("gpt-oss-120b");
  });

  it("is on every screen: under each input box, before sign-in, and not duplicated by the old notices", () => {
    expect(source("components/QueryPanel/ChatPanel.tsx")).toMatch(/<AiNote \/>/);
    expect(source("components/InputStepper/NaturalLanguageInputStep/NaturalLanguageInputStep.tsx")).toMatch(/<AiNote \/>/);
    for (const file of [
      "components/QueryPanel/PromptInput.tsx",
      "components/QueryPanel/ChatPanel.tsx",
      "components/Consent/ConsentGate.tsx",
      "components/InputStepper/NaturalLanguageInputStep/NaturalLanguageInputStep.tsx",
    ]) {
      expect(source(file)).not.toMatch(/AiNotice/);
    }
    expect(source("lib/consent.ts")).not.toMatch(/aiNotice/);
  });

  it("the link opens a page that exists, and the footer lists it with the usage rules and the privacy page", () => {
    expect(STRINGS).toHaveProperty(AI_NOTE_TEXT.link.page);
    expect(STRINGS).toHaveProperty(`${AI_NOTE_TEXT.link.page}Title`);
    const footer = source("components/Footer/Footer.tsx");
    expect(footer).toContain('"howitworks"');
    expect(footer).toContain('"usage"');
    expect(footer).toContain('"legal"');
  });
});

describe("35a: the draft pages", () => {
  const text = (key: keyof typeof STRINGS) => STRINGS[key];

  it("the outdated Trusted AI claims and the account switch-off are gone", () => {
    const all = Object.values(STRINGS).join("\n");
    expect(all).not.toMatch(/Llama/i);
    expect(all).not.toMatch(/re-train/i);
    expect(all).not.toMatch(/switched off for your account/i);
  });

  it("every new text is marked as a draft, and the DPO's placeholders stay in brackets", () => {
    for (const key of ["howitworks", "usage"] as const) expect(text(key)).toContain("[Draft, pending");
    expect(text("legal")).toContain("[Draft, pending the team's and the DPO's review]");
    expect(text("usage")).toContain("[to be set by the owner");
    expect(text("howitworks")).toContain("[contact address");
    expect(text("legal")).toContain("[operator, and the model provider behind it]");
  });

  it("the privacy page carries the purpose, no expiry, no training, self-harm", () => {
    const legal = text("legal");
    expect(legal).toContain("analyse mistakes and missing functionality, improve SPOT over time, and build test cases that keep it safe");
    expect(legal).toContain("not used to train the language model, and never were");
    expect(legal).toContain("without an expiry until the storage limit");
    expect(legal).toContain("not stored, even if you agree");
    expect(legal).toContain("Flagged by mistake?");
    expect(legal).toContain("Matomo never receives what you type");
    expect(legal).toContain("SPOT's server asks Nominatim, not your browser");
    expect(legal).not.toMatch(/Nominatim does not process/);
    expect(legal).not.toContain("We do not process any non-anonymised data");
    expect(CONSENT_TEXT.explanation).toContain("not used to train the language model, and never was");
    expect(CONSENT_TEXT.explanation).not.toContain("find and fix mistakes");
  });
});

// The minimal record of a self-harm message (the route and requestLog) is in the one API now: api/tests runs its cases.

describe("35a: the button 'flagged by mistake?'", () => {
  // The route (/api/reportFlag: the one message stored only when it is sent; an empty or unsigned one stores
  // nothing) is in the one API now: api/tests/test_web.py runs this case against it.

  it("the card sends nothing until the second click, and the first click only shows the question", () => {
    const panel = source("components/QueryPanel/ChatPanel.tsx");
    // sendFlagReport is called only from the send handler of the confirmation step
    expect(panel.match(/sendFlagReport\(/g)).toHaveLength(1);
    expect(panel).toMatch(/const send = \(\) => \{\s+setStep\("sending"\);\s+sendFlagReport/);
    expect(panel).toMatch(/onClick=\{\(\) => setStep\("asking"\)\}/);
    expect(FLAG_TEXT.explain).toContain("Nothing is sent unless you press the button");
    expect(source("lib/apiServices.ts").match(/\/api\/reportFlag/g)).toHaveLength(1);
  });
});
