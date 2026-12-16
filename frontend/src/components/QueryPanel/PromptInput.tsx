import { useQueryClient } from "@tanstack/react-query";
import { SearchIcon } from "lucide-react";
import React, { KeyboardEvent, useEffect, useState } from "react";

import AiNote from "@/components/AiNote";
import ConsentGate, { useConsentAnswer } from "@/components/Consent";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { CANT_DO_LINE } from "@/lib/interface36";
import { chatMapView } from "@/lib/mapBounds";
import { setPendingPhoto } from "@/lib/pendingPhoto";
import { searchDisabled, transformQueryKey } from "@/lib/promptInput";
import { cn, trackAction } from "@/lib/utils";
import useChatStore from "@/stores/useChatStore";
import useGlobalStore from "@/stores/useGlobalStore";
import useMapStore from "@/stores/useMapStore";
import useSpotQueryStore from "@/stores/useSpotQueryStore";

import PhotoAttach, { AttachedPhoto } from "./PhotoAttach";
import SearchFlow from "./SearchFlow";
import SearchStatusBar from "./SearchStatusBar";

// Small cities and towns on purpose: the search area is what drives how long
// the OpenStreetMap query takes, and these still have plenty of matches.
const EXAMPLES = [
  "a bike parking next to a train station in Delft",
  "a playground within 200 m of a school in Heidelberg",
  "a pharmacy next to a supermarket in Leiden",
];

// A photo with no typed message (the message is optional): the chat still needs
// some text, so this fills in for it; the photo and the objects it finds carry the real content.
const PHOTO_ONLY_MESSAGE = "I'm attaching a photo.";

const PromptInput = () => {
  const naturalLanguageSentence = useSpotQueryStore(
    (state) => state.naturalLanguageSentence
  );
  const setNaturaLanguageSentence = useSpotQueryStore(
    (state) => state.setNaturaLanguageSentence
  );
  const resetSteps = useGlobalStore((state) => state.resetSteps);
  const nextStep = useGlobalStore((state) => state.nextStep);
  const setSearchActive = useGlobalStore((state) => state.setSearchActive);
  const searchActive = useGlobalStore((state) => state.searchActive);
  const imageUploadEnabled = useChatStore((state) => state.imageUploadEnabled);
  const queryClient = useQueryClient();

  const [inputValue, setInputValue] = useState(naturalLanguageSentence);
  const [photo, setPhoto] = useState<AttachedPhoto | null>(null);
  // No message before the user has answered whether what they type is stored.
  const { agreed, ready } = useConsentAnswer();
  const unanswered = agreed === null;

  useEffect(() => {
    setInputValue(naturalLanguageSentence);
  }, [naturalLanguageSentence]);

  const search = (sentence: string) => {
    if (unanswered) return;
    const text = sentence.trim() || (photo ? PHOTO_ONLY_MESSAGE : "");
    if (searchDisabled(text, searchActive)) return;
    if (photo) {
      setPendingPhoto(photo.image, chatMapView(useMapStore.getState().bounds));
      setPhoto(null);
    }
    // The same sentence again is a new search, not the cached answer.
    queryClient.removeQueries({ queryKey: transformQueryKey(text) });
    resetSteps();
    nextStep();
    setSearchActive(true);
    // Never the sentence itself: Matomo gets no free text.
    trackAction("promptInput", "search");
    setNaturaLanguageSentence(text);
  };

  const handleKeyPress = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      search(inputValue);
    }
  };

  const isDisabled = unanswered || searchActive || (inputValue.trim() === "" && !photo);

  return (
    <div className="flex flex-col flex-1 min-h-0 gap-3">
      <h3 className="text-lg font-semibold shrink-0">Your search</h3>

      {/* Fills the column with something useful rather than white space, and
          doubles as an explanation of what the search understands. */}
      <div className="flex flex-col flex-1 min-h-0 gap-2 overflow-y-auto">
        <p className="text-sm text-gray-500">
          Describe what you are looking for and how the places relate to each
          other. For example:
        </p>
        <p className="text-xs text-gray-500" data-testid="cant-do">
          {CANT_DO_LINE}
        </p>
        {EXAMPLES.map((example) => (
          <button
            key={example}
            type="button"
            onClick={() => search(example)}
            disabled={unanswered}
            className="px-3 py-2 text-sm text-left text-gray-700 transition-colors border border-gray-200 rounded-md hover:border-gray-400 hover:bg-gray-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50 disabled:cursor-not-allowed"
          >
            {example}
          </button>
        ))}
      </div>

      {unanswered && ready && <ConsentGate />}
      <div className="flex flex-col gap-2 shrink-0 empty:hidden">
        <SearchFlow />
        <SearchStatusBar />
      </div>
      <form className="flex flex-col gap-2 pt-3 border-t shrink-0">
        <Textarea
          placeholder="Describe your search…"
          onChange={({ target: { value } }) => setInputValue(value)}
          value={inputValue}
          onKeyDown={handleKeyPress}
          rows={3}
          maxLength={2000}
          aria-label="Describe your search"
        />
        <PhotoAttach
          imageUploadEnabled={imageUploadEnabled}
          disabled={unanswered}
          photo={photo}
          onPhoto={setPhoto}
          onClear={() => setPhoto(null)}
        />
        <Button
          onClick={() => search(inputValue)}
          type="button"
          disabled={isDisabled}
          className={cn(isDisabled ? "cursor-not-allowed" : "cursor-pointer")}
        >
          <SearchIcon className="w-4 h-4" />
          Search
        </Button>
        <AiNote />
      </form>
    </div>
  );
};

export default PromptInput;
