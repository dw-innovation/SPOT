import { useQuery } from "@tanstack/react-query";
import { useEffect } from "react";
import { toast } from "react-toastify";

import { errorReport } from "@/lib/apiErrors";
import {
  fetchNLToSpotQueryTransformation,
  validateSpotQuery,
} from "@/lib/apiServices";
import { clearLastSearch, firstAnswerStep } from "@/lib/chat";
import { panToPlace } from "@/lib/focus";
import { candidateOptions } from "@/lib/interface36";
import { searchBox } from "@/lib/mapBounds";
import { transformQueryKey } from "@/lib/promptInput";
import { currentRun, isCurrentRun } from "@/lib/searchControl";
import useChatStore from "@/stores/useChatStore";
import useGlobalStore from "@/stores/useGlobalStore";
import useMapStore from "@/stores/useMapStore";
import useSpotQueryStore from "@/stores/useSpotQueryStore";

// What the NLP API says it had to leave out of the search, e.g. an object no OSM
// tags were found for (type "objectDropped"); the chat API sends none.
// Returns whether any warning was shown.
const showWarnings = (warnings: unknown): boolean => {
  if (!Array.isArray(warnings)) return false;
  let shown = false;
  for (const warning of warnings) {
    if (typeof warning?.message === "string" && warning.message) {
      toast.warning(warning.message);
      shown = true;
    }
  }
  return shown;
};

const NaturalLanguageTransformationStep = () => {
  const nextStep = useGlobalStore((state) => state.nextStep);
  const naturalLanguageSentence = useSpotQueryStore(
    (state) => state.naturalLanguageSentence
  );
  const setSpotQuery = useSpotQueryStore((state) => state.setSpotQuery);
  const setSearchAreaBBox = useSpotQueryStore(
    (state) => state.setSearchAreaBBox
  );
  const setErrorType = useGlobalStore((state) => state.setError);
  const toggleDialog = useGlobalStore((state) => state.toggleDialog);
  const setSearchActive = useGlobalStore((state) => state.setSearchActive);
  const bounds = useMapStore((state) => state.bounds);
  const setChat = useChatStore((state) => state.setChat);
  const resetChat = useChatStore((state) => state.reset);

  const { data, error, isSuccess, isError } = useQuery({
    queryKey: transformQueryKey(naturalLanguageSentence),
    queryFn: ({ signal }) => fetchNLToSpotQueryTransformation(naturalLanguageSentence, signal),
    enabled: !!naturalLanguageSentence,
    retry: false,
  });

  useEffect(() => {
    if (isSuccess && data) {
      // if transformation was successful and returned data
      const spotQuery = data.imr;

      const step = firstAnswerStep(data);
      // Nothing to search: the NLP API answers a request map data cannot answer (a travel
      // time, opening hours, prices) with no nodes and a "nothingToSearch" warning. Say so
      // and stop, instead of running an empty search that the query API rejects.
      if (step === "nothingToSearch") {
        if (!showWarnings(data.warnings)) {
          toast.warning("This request has nothing to search on the map.");
        }
        setSearchActive(false);
        return;
      }
      // The chat answered without a search (a question back, or the message was declined:
      // RM pkg5, a declined message is never searched): show its reply and wait
      // for the next message, which searches once it has something to search. The empty
      // query replaces the last search, so the next message does not refine that one.
      if (step === "chatOnly") {
        // A place shown on the map (or a question back) leaves no old search behind either.
        clearLastSearch();
        setSpotQuery(spotQuery);
        setChat(data.history, data.query, data.refusal, data.model, data.image_objects, data.image_status);
        // "show me Paris" moves the map; close tag candidates become buttons.
        if (data.focus && !data.refusal) void panToPlace(data.focus);
        useChatStore.getState().setCandidates(data.refusal ? [] : candidateOptions(data.tag_candidates));
        setSearchActive(false);
        return;
      }

      // validate SpotQuery; a search stopped or replaced by a new chat meanwhile is dropped
      const started = currentRun();
      validateSpotQuery(spotQuery, naturalLanguageSentence)
        .then(() => {
          if (!isCurrentRun(started)) return;
          clearLastSearch();
          setSpotQuery(spotQuery);
          showWarnings(data.warnings);
          // Only the chat API returns a history; it starts a new chat.
          if (data.history) {
            setChat(data.history, data.query, null, data.model, data.image_objects, data.image_status);
            useChatStore.getState().setCandidates(candidateOptions(data.tag_candidates));
          } else {
            resetChat();
          }
          if (spotQuery.area.type === "bbox") {
            setSearchAreaBBox(searchBox(bounds));
          }
          nextStep();
        })
        .catch((validationError) => {
          if (!isCurrentRun(started)) return;
          const { type, details } = errorReport(validationError);
          setErrorType(type, details);
          setSearchActive(false);
          toggleDialog("error");
        });
    }
  }, [
    isSuccess,
    data,
    naturalLanguageSentence,
    setSpotQuery,
    setChat,
    resetChat,
    bounds,
    nextStep,
    setErrorType,
    toggleDialog,
    setSearchActive,
  ]);

  useEffect(() => {
    if (isError && error) {
      const { type, details } = errorReport(error);
      setErrorType(type, details);

      setSearchActive(false);
      toggleDialog("error");
    }
  }, [isError, error, setErrorType, toggleDialog, setSearchActive]);

  // Progress is shown by the status bar above the input.
  return null;
};

export default NaturalLanguageTransformationStep;
