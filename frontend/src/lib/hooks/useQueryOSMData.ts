import { QueryKey, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";

import useChatStore from "@/stores/useChatStore";
import useGlobalStore from "@/stores/useGlobalStore";
import useSpotQueryStore from "@/stores/useSpotQueryStore";

import { errorReport } from "../apiErrors";
import { fetchOSMData } from "../apiServices";
import { searchErrorOf, searchResultOf } from "../chatResult";
import { setResults } from "../utils";

type Props = {
  onSuccessCallbacks?: ((data: OSMData) => void)[];
  onErrorCallbacks?: ((error: Error) => void)[];
  onSettled?: () => void;
};

type OSMData = {
  results: {
    features: Array<any>;
  };
};

const useQueryOSMData = ({
  onSuccessCallbacks,
  onErrorCallbacks,
  onSettled,
}: Props) => {
  const queryClient = useQueryClient();
  const spotQuery = useSpotQueryStore((state) => state.spotQuery);
  const setError = useGlobalStore((state) => state.setError);
  const toggleDialog = useGlobalStore((state) => state.toggleDialog);
  const setNotice = useChatStore((state) => state.setNotice);
  const setSearchResult = useChatStore((state) => state.setSearchResult);

  const queryKey: QueryKey = ["osmData", JSON.stringify(spotQuery)];

  const queryResult = useQuery<OSMData, Error>({
    queryKey,
    // The signal lets the X in the status box abort the query (searchControl.stopSearch).
    queryFn: ({ signal }) =>
      fetchOSMData({
        spotQuery,
        prompt: useSpotQueryStore.getState().naturalLanguageSentence,
        signal,
      }),
    enabled: false,
    retry: false,
  });

  const { data, error, isSuccess, isError } = queryResult;

  const previousSpotQuery = useRef(spotQuery);
  const hasMounted = useRef(false);

  useEffect(() => {
    if (
      JSON.stringify(previousSpotQuery.current) !== JSON.stringify(spotQuery)
    ) {
      previousSpotQuery.current = spotQuery;
    }
  }, [JSON.stringify(spotQuery)]);

  useEffect(() => {
    if (!hasMounted.current) return;
    if (isSuccess && data) {
      setResults(data, spotQuery.area);
      setSearchResult(searchResultOf(data), JSON.stringify(spotQuery));
      if (data.results.features.length === 0) {
        // Still reported through setError so it is tracked, but shown inline:
        // an empty result set is a normal answer, not a reason to interrupt.
        setNotice(
          "No results in the search area. Try different wording, a larger area, or edit the search tags."
        );
        setError("noResults");
      } else {
        setNotice(null);
      }

      if (onSuccessCallbacks) {
        onSuccessCallbacks.forEach((callback) => {
          if (typeof callback === "function") {
            callback(data);
          }
        });
      }
    }
  }, [isSuccess, data]);

  useEffect(() => {
    if (!hasMounted.current) return;
    if (isError && error) {
      setNotice(null);
      setSearchResult(searchErrorOf(error), JSON.stringify(spotQuery));
      const { type, details } = errorReport(error);
      setError(type, details);
      toggleDialog("stepperError", true);

      if (onErrorCallbacks) {
        onErrorCallbacks.forEach((callback) => {
          if (typeof callback === "function") {
            callback(error);
          }
        });
      }
    }
  }, [isError, error]);

  useEffect(() => {
    if (!hasMounted.current) return;
    if ((isSuccess || isError) && onSettled) {
      onSettled();
    }
  }, [isSuccess, isError]);

  useEffect(() => {
    hasMounted.current = true;
  }, []);

  const queryOSM = async () => {
    await queryClient.cancelQueries();
    queryResult.refetch();
  };

  return { ...queryResult, queryOSM };
};

export default useQueryOSMData;
