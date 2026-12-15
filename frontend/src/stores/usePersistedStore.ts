import { create } from "zustand";
import { createJSONStorage, persist } from "zustand/middleware";

import { PersistedStoreInterface } from "@/types/stores/PersistedStore.interface";

const usePersistedStore = create(
  persist<PersistedStoreInterface>(
    (set, get) => ({
      // Off until the user switches it on: it was on by default, without consent.
      trackingEnabled: false,
      toggleTracking: (newState) => {
        set(() => ({
          trackingEnabled:
            newState === undefined ? !get().trackingEnabled : newState,
        }));
      },
    }),
    {
      name: "dw-kid2-spot-storage",
      storage: createJSONStorage(() => localStorage),
      // Version 1: a stored "on" from before was the old default, not
      // the user's choice, so it is reset to off once.
      version: 1,
      migrate: (persisted, version) =>
        ({
          ...(persisted as object),
          ...(version < 1 ? { trackingEnabled: false } : {}),
        }) as PersistedStoreInterface,
    }
  )
);
export default usePersistedStore;
