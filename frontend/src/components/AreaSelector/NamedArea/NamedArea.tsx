import { useQuery } from "@tanstack/react-query";
import React, { useEffect, useState } from "react";

import LoadingSpinner from "@/components/LoadingSpinner";
import Select from "@/components/Select";
import { fetchAreas } from "@/lib/apiServices";
import { candidateLabel } from "@/lib/geocoding";
import { calculateSurface, trackAction } from "@/lib/utils";
import useGlobalStore from "@/stores/useGlobalStore";
import useMapStore from "@/stores/useMapStore";
import useResultsStore from "@/stores/useResultsStore";
import useSpotQueryStore from "@/stores/useSpotQueryStore";
import { NominatimArea } from "@/types/nominatim";

import SurfaceAlert from "../SurfaceAlert";

// Two candidates can share a display name (Paris the city and Paris the
// département), so a candidate is picked by its OSM id.
const areaKey = (area: NominatimArea) => `${area.osm_type}/${area.osm_id}`;

const NamedArea = () => {
  const [selectedAreaKey, setSelectedAreaKey] = useState("");
  const [surface, setSurface] = useState<number>(0);
  const area = useSpotQueryStore((state) => state.spotQuery.area);
  const areaType = area.type;
  const areaName = areaType === "area" ? area.value : "";
  const [detectedValue] = useState(areaName);
  const setBounds = useMapStore((state) => state.setBounds);
  const setErrorType = useGlobalStore((state) => state.setError);
  const nextStep = useGlobalStore((state) => state.nextStep);
  const setSearchAreaName = useSpotQueryStore(
    (state) => state.setSearchAreaName
  );
  const setSearchAreaGeometry = useSpotQueryStore(
    (state) => state.setSearchAreaGeometry
  );
  const toggleDialog = useGlobalStore((state) => state.toggleDialog);
  const setSearchActive = useGlobalStore((state) => state.setSearchActive);

  const queryKey = ["fetchAreas", detectedValue];

  const {
    data: suggestedAreas,
    isFetching,
    isError,
  } = useQuery<NominatimArea[]>({
    queryKey,
    queryFn: () => fetchAreas(areaName),
    enabled: !!areaName && areaType !== "bbox",
    retry: false,
  });

  useEffect(() => {
    if (areaType === "bbox" || !suggestedAreas) return;
    if (suggestedAreas.length === 0) {
      setSearchActive(false);
      setErrorType("noLocations");
      toggleDialog("error", true);

      return;
    }

    const displayName = suggestedAreas[0].display_name
      ? suggestedAreas[0].display_name
      : "";

    setSelectedAreaKey(areaKey(suggestedAreas[0]));
    setSearchAreaName(displayName);
    setSearchAreaGeometry(suggestedAreas[0].geojson);

    if (suggestedAreas && suggestedAreas.length === 1) {
      trackAction("inputStepper", "areaSet");
      const bounds = suggestedAreas[0].boundingbox.map((b) => parseFloat(b));
      setBounds([
        [bounds[0], bounds[2]],
        [bounds[1], bounds[3]],
      ]);
      nextStep();
    }
  }, [suggestedAreas, setSearchAreaName, nextStep]);

  useEffect(() => {
    if (areaType === "bbox") {
      nextStep();
    }
  }, [areaType, nextStep]);

  useEffect(() => {
    if (suggestedAreas) {
      const suggestion = suggestedAreas.find(
        (a) => areaKey(a) === selectedAreaKey
      );
      if (suggestion) {
        // Outline the picked area at once, before the search runs.
        useResultsStore.getState().setSearchArea({
          type: "FeatureCollection",
          features: [
            { type: "Feature", geometry: suggestion.geojson, properties: {} },
          ],
        });
        setSurface(calculateSurface(suggestion.geojson));
        const bounds = suggestion.boundingbox.map((b) => parseFloat(b));
        setBounds([
          [bounds[0], bounds[2]],
          [bounds[1], bounds[3]],
        ]);
      }
    }
  }, [selectedAreaKey, suggestedAreas, setBounds]);

  useEffect(() => {
    if (isError) {
      setErrorType("errorFetchingSuggestions");
    }
  }, [isError, setErrorType]);

  const options =
    suggestedAreas?.map((area) => ({
      // name, kind, region and country: places of one name told apart
      label: candidateLabel(area),
      value: areaKey(area),
    })) || [];

  const handleSetArea = (value: string) => {
    const suggestion = suggestedAreas?.find((a) => areaKey(a) === value);

    if (!suggestion) return;

    trackAction("inputStepper", "areaSet");
    setSelectedAreaKey(value);
    setSurface(calculateSurface(suggestion.geojson));

    const bounds = suggestion.boundingbox.map((b) => parseFloat(b));
    setBounds([
      [bounds[0], bounds[2]],
      [bounds[1], bounds[3]],
    ]);

    setSearchAreaName(suggestion.display_name);
    setSearchAreaGeometry(suggestion.geojson);
  };

  return (
    <>
      {!isFetching && (
        <p className="text-sm text-muted-foreground">
          We have detected{" "}
          <span className="font-semibold contents">&quot;{areaName}&quot;</span>{" "}
          as search area from your input. Please confirm or select another area
          from the list.
          {options.length > 1 &&
            ` ${options.length} places match this name; the first is outlined on the map.`}
        </p>
      )}

      {isFetching ? (
        <div className="flex items-center gap-2">
          <LoadingSpinner />
          Loading suggestions
        </div>
      ) : isError ? (
        <div>Error</div>
      ) : options.length > 0 ? (
        <>
          <Select
            options={options}
            value={selectedAreaKey}
            onSelect={handleSetArea}
            className="max-w-full"
            defaultValue={options[0]}
          />
          <SurfaceAlert surface={surface} />
        </>
      ) : null}
    </>
  );
};

export default NamedArea;
