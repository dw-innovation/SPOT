import useGlobalStore from "@/stores/useGlobalStore";
import useMapStore from "@/stores/useMapStore";
import useSpotQueryStore from "@/stores/useSpotQueryStore";
import useStreetViewStore from "@/stores/useStreetViewStore";

import { ApiError, readApiError } from "./apiErrors";
import { fetchOSMData } from "./apiServices";
import { searchBox } from "./mapBounds";
import { setResults } from "./utils";

const convertAreaToBbox = (bounds: [number, number][]): { type: "bbox"; bbox: number[] } => ({
  type: "bbox",
  bbox: searchBox(bounds),
});

export const saveSession = async (
  stores: { name: string; getState: () => Record<string, any> }[]
): Promise<string> => {
  const combinedStoreData: Record<string, any> = {};

  for (const store of stores) {
    const state = store.getState();
    const storeData: Record<string, any> = {};

    for (const key in state) {
      if (
        Object.hasOwnProperty.call(state, key) &&
        typeof state[key] !== "function"
      ) {
        storeData[key] = state[key];
      }
    }

    combinedStoreData[store.name] = storeData;
  }

  // Replace area with current bbox and strip geometry polygon
  if (combinedStoreData.useSpotQueryStore?.spotQuery?.area && combinedStoreData.useMapStore?.bounds) {
    combinedStoreData.useSpotQueryStore = {
      ...combinedStoreData.useSpotQueryStore,
      spotQuery: {
        ...combinedStoreData.useSpotQueryStore.spotQuery,
        area: convertAreaToBbox(combinedStoreData.useMapStore.bounds),
      },
    };
  }

  const response = await fetch("/api/saveSession", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ data: combinedStoreData }),
  });

  // A failed save must not hand out a ".../undefined" link as if it worked.
  if (!response.ok) {
    throw await readApiError(response, "sessionNotSaved");
  }
  const result = await response.json().catch(() => undefined);
  if (typeof result?.id !== "string" || !result.id) {
    throw new ApiError({ errorType: "sessionNotSaved", status: response.status });
  }
  return `${window.location.origin}/${result.id}`;
};

export const loadSession = async (sessionData: Record<string, any>) => {
  const toggleDialog = useGlobalStore.getState().toggleDialog;

  const stores = {
    useMapStore: useMapStore.getState().initialize,
    useStreetViewStore: useStreetViewStore.getState().initialize,
    useSpotQueryStore: useSpotQueryStore.getState().initialize,
  };

  Object.entries(stores).forEach(([key, initFn]) => {
    sessionData[key] && initFn(sessionData[key]);
  });

  toggleDialog("inputStepper", false);
  toggleDialog("queryOSM");
  toggleDialog("loadSession", false);

  const { spotQuery, naturalLanguageSentence } = useSpotQueryStore.getState();

  await fetchOSMData({ spotQuery, prompt: naturalLanguageSentence }).then((data) => {
    if (data) {
      setResults(data, spotQuery.area);
      toggleDialog("queryOSM", false);
    }
  });
};
