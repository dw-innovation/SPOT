import React, { useEffect, useMemo, useRef, useState } from "react";

import LoadingSpinner from "@/components/LoadingSpinner";
import { Button } from "@/components/ui/button";
import { errorLine } from "@/lib/apiErrors";
import { validateSpotQuery } from "@/lib/apiServices";
import useQueryOSMData from "@/lib/hooks/useQueryOSMData";
import { findQueryProblems } from "@/lib/spotQuery";
import { cn } from "@/lib/utils";
import useGlobalStore from "@/stores/useGlobalStore";
import useSpotQueryStore from "@/stores/useSpotQueryStore";
import { SpotQuery } from "@/types/spotQuery";

const ApplyButton = () => {
  const [isUnchanged, setIsUnchanged] = useState(true);
  const [isValidating, setIsValidating] = useState(false);
  const [applyError, setApplyError] = useState<string | null>(null);
  const toggleDialog = useGlobalStore((state) => state.toggleDialog);
  const clearError = useGlobalStore((state) => state.clearError);
  const spotQuery = useSpotQueryStore((state) => state.spotQuery);
  const { isLoading, queryOSM } = useQueryOSMData({});

  const prevSpotQueryRef = useRef<SpotQuery>(spotQuery);

  // What the query API would refuse (an empty group, a rule without key,
  // a cluster without a count) blocks Apply and is named below the button.
  const problems = useMemo(() => findQueryProblems(spotQuery), [spotQuery]);

  useEffect(() => {
    setApplyError(null);
    if (prevSpotQueryRef.current === spotQuery) {
      setIsUnchanged(true);
    } else {
      setIsUnchanged(false);
      prevSpotQueryRef.current = spotQuery;
    }
  }, [spotQuery]);

  const isDisabled = isUnchanged || isValidating || problems.length > 0;

  const handleButtonClick = async () => {
    // The query API validates before it runs, as the search flow does, so a
    // bad edit shows its reason here instead of failing the search.
    setIsValidating(true);
    try {
      await validateSpotQuery(
        spotQuery,
        useSpotQueryStore.getState().naturalLanguageSentence
      );
    } catch (error) {
      setApplyError(errorLine(error));
      return;
    } finally {
      setIsValidating(false);
    }

    toggleDialog("entityEditor", false);
    toggleDialog("error", false);
    clearError();
    queryOSM();
  };

  return (
    <div className="flex flex-col items-end gap-1">
      <Button
        onClick={handleButtonClick}
        variant={"secondary"}
        disabled={isDisabled}
        className={cn(isDisabled ? "cursor-not-allowed" : "cursor-pointer")}
      >
        {(isLoading || isValidating) && <LoadingSpinner />} Apply Changes
      </Button>
      {problems.length > 0 && !isUnchanged && (
        <ul className="text-sm text-red-600 list-disc pl-4">
          {problems.map((problem, index) => (
            <li key={index}>{problem}</li>
          ))}
        </ul>
      )}
      {applyError && <p className="text-sm text-red-600">{applyError}</p>}
    </div>
  );
};

export default ApplyButton;
