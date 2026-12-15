import { useQuery } from "@tanstack/react-query";
import React, { useEffect } from "react";

import LoadingSpinner from "@/components/LoadingSpinner";
import { NOMINATIM_PAUSE_MS, searchNominatim } from "@/lib/apiServices";
import {
  AreaNotFoundError,
  areaPhrase,
  flexibleAreaShape,
  resolveFlexibleArea,
  shapeBounds,
} from "@/lib/areaResolve";
import { trackAction } from "@/lib/utils";
import useGlobalStore from "@/stores/useGlobalStore";
import useMapStore from "@/stores/useMapStore";
import useResultsStore from "@/stores/useResultsStore";
import useSpotQueryStore from "@/stores/useSpotQueryStore";

/**
 * A circle around a point, a band along a line or several places (imr.v2):
 * looked up (lib/areaResolve.ts), outlined on the map, and the
 * search goes on. There is nothing to pick: a circle's point and a band's
 * line are Nominatim's first answer, several places the first candidate of
 * each.
 */
const FlexibleArea = () => {
  const area = useSpotQueryStore((state) => state.spotQuery.area);
  const setSpotQuery = useSpotQueryStore((state) => state.setSpotQuery);
  const setBounds = useMapStore((state) => state.setBounds);
  const nextStep = useGlobalStore((state) => state.nextStep);
  const setErrorType = useGlobalStore((state) => state.setError);
  const toggleDialog = useGlobalStore((state) => state.toggleDialog);
  const setSearchActive = useGlobalStore((state) => state.setSearchActive);

  const { data, error, isFetching } = useQuery({
    queryKey: ["resolveFlexibleArea", JSON.stringify(area)],
    queryFn: () => {
      let calls = 0;
      return resolveFlexibleArea(area, async (q) => {
        // Pause before every lookup after the first: Nominatim allows one request a second.
        if (calls++ > 0) await new Promise((resolve) => setTimeout(resolve, NOMINATIM_PAUSE_MS));
        return searchNominatim(q);
      });
    },
    retry: false,
  });

  useEffect(() => {
    if (!data) return;
    const shape = flexibleAreaShape(data);
    if (shape) {
      useResultsStore.getState().setSearchArea(shape);
      setBounds(shapeBounds(shape));
    }
    const current = useSpotQueryStore.getState().spotQuery;
    setSpotQuery({ ...current, area: data });
    trackAction("inputStepper", "areaSet");
    nextStep();
  }, [data, setBounds, setSpotQuery, nextStep]);

  useEffect(() => {
    if (!error) return;
    setSearchActive(false);
    setErrorType(error instanceof AreaNotFoundError ? "noLocations" : "errorFetchingSuggestions");
    toggleDialog("error", true);
  }, [error, setErrorType, setSearchActive, toggleDialog]);

  return isFetching ? (
    <div className="flex items-center gap-2">
      <LoadingSpinner />
      Looking up the search area ({areaPhrase(area)})
    </div>
  ) : (
    <p className="text-sm text-muted-foreground">Search area: {areaPhrase(area)}.</p>
  );
};

export default FlexibleArea;
