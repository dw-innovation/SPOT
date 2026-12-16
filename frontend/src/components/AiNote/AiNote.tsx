import React, { useEffect } from "react";

import { AI_NOTE_TEXT } from "@/lib/consent";
import { trackAction } from "@/lib/utils";
import useChatStore from "@/stores/useChatStore";
import useGlobalStore from "@/stores/useGlobalStore";

/**
 * The note under the chat's input (safeguards P1, EU AI Act Art. 50): one small line, permanent, under every input
 * box, also before sign-in and while a question is open. It names the language model once known (the chat API's
 * `model` field) and links the chat assistant's page. DRAFT wording for the team's and the DPO's review
 * (lib/consent.ts).
 */
export const AiNoteView = ({
  model,
  onOpen,
}: {
  model: string | null;
  onOpen: (page: string) => void;
}) => (
  <p data-testid="ai-note" lang="en" className="text-[11px] leading-snug text-gray-500">
    {AI_NOTE_TEXT.lead}
    {model && <span data-testid="ai-note-model"> Model: {model}.</span>}{" "}
    <a
      href="#"
      className="underline hover:no-underline"
      onClick={(e) => {
        e.preventDefault();
        onOpen(AI_NOTE_TEXT.link.page);
      }}
    >
      {AI_NOTE_TEXT.link.label}
    </a>
  </p>
);

const AiNote = () => {
  const model = useChatStore((state) => state.model);
  const setModel = useChatStore((state) => state.setModel);
  const setImageUploadEnabled = useChatStore((state) => state.setImageUploadEnabled);
  const setDialogData = useGlobalStore((state) => state.setDialogData);
  const toggleDialog = useGlobalStore((state) => state.toggleDialog);

  // Before the first answer the page asks for the model's name once, so the note names it from the
  // start; the same call also says whether the chat server has photo search on (the
  // attach button shows only then).
  useEffect(() => {
    if (model) return;
    let live = true;
    fetch("/api/chatModel")
      .then((response) => (response.ok ? response.json() : null))
      .then((body) => {
        if (!live) return;
        if (typeof body?.model === "string") setModel(body.model);
        if (typeof body?.imageUpload === "boolean") setImageUploadEnabled(body.imageUpload);
      })
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [model, setModel, setImageUploadEnabled]);

  const open = (page: string) => {
    trackAction("click", "ai-note", "page");
    setDialogData("info", page);
    toggleDialog("info", true);
  };

  return <AiNoteView model={model} onOpen={open} />;
};

export default AiNote;
