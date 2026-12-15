import { useIsFetching, useIsMutating, useQueryClient } from "@tanstack/react-query";
import React from "react";

import { stopSearch } from "@/lib/searchControl";
import useGlobalStore from "@/stores/useGlobalStore";

import StepStatus from "../InputStepper/StepStatus";

// One status line that sits on top of the input, so progress is always in the
// same place whichever step of the search is running. Its X stops the step.
const SearchStatusBar = () => {
  const queryClient = useQueryClient();
  const fetching = useIsFetching({ queryKey: ["transformNLToSpotQuery"] });
  const mutating = useIsMutating();
  const analyzing = fetching > 0 || mutating > 0;
  const queryingMap = useGlobalStore(
    (state) => state.searchActive && state.currentStep === 3
  );
  const stop = () => stopSearch(queryClient);

  if (analyzing) return <StepStatus label="Analyzing your search…" onStop={stop} />;
  if (queryingMap) return <StepStatus label="Querying OpenStreetMap…" onStop={stop} />;
  return null;
};

export default SearchStatusBar;
