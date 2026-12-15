import { useQuery } from "@tanstack/react-query";
import { useEffect } from "react";

import { errorReport } from "@/lib/apiErrors";
import {
  fetchNLToSpotQueryTransformation,
  validateSpotQuery,
} from "@/lib/apiServices";
import { candidateOptions } from "@/lib/interface36";
import { searchBox } from "@/lib/mapBounds";
import useChatStore from "@/stores/useChatStore";
import useGlobalStore from "@/stores/useGlobalStore";
import useMapStore from "@/stores/useMapStore";
import useSpotQueryStore from "@/stores/useSpotQueryStore";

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
    queryKey: ["transformNLToSpotQuery", naturalLanguageSentence],
    queryFn: () => fetchNLToSpotQueryTransformation(naturalLanguageSentence),
    enabled: !!naturalLanguageSentence,
    retry: false,
  });

  useEffect(() => {
    if (isSuccess && data) {
      // if transformation was successful and returned data
      const spotQuery = data.imr;

      // validate SpotQuery
      validateSpotQuery(spotQuery)
        .then(() => {
          setSpotQuery(spotQuery);
          // Only the chat API returns a history; it starts a new chat.
          if (data.history) {
            setChat(data.history, data.query, null, data.model);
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
          setErrorType(validationError.message, {
            stack: validationError.stack,
          });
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
