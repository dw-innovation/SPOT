import useSpotQueryStore from "@/stores/useSpotQueryStore";

/** The prompt and the query at the time of a crash, for its error record. */
export const crashContext = (): { prompt?: string; spotQuery?: unknown } => {
  try {
    const { naturalLanguageSentence, spotQuery } = useSpotQueryStore.getState();
    return { prompt: naturalLanguageSentence || undefined, spotQuery };
  } catch {
    // A crash report must go out even when the store is what broke.
    return {};
  }
};
