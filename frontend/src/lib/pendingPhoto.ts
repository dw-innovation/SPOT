// The photo attached to the very first message of a chat.
// PromptInput's own "Search" button starts the first turn through NaturalLanguageTransformationStep,
// a sibling component whose query function only takes the sentence (transformQueryKey); there is no
// chat store yet for an unstarted chat to carry the photo through. This module-level slot (the same
// non-reactive pattern as searchControl.ts's run counter) hands it across that one gap: set just
// before the sentence triggers the query, taken once when the query function builds the request,
// so a retried or re-rendered query never resends an old photo.
//
// Every later turn (once the chat has started) goes through ChatPanel instead, which calls
// fetchChatTurn directly and so needs no such slot: it keeps its own pending photo as component state.

type PendingPhoto = { image: string; mapView: [number, number, number, number] | null };

let pending: PendingPhoto | null = null;

export const setPendingPhoto = (image: string, mapView: [number, number, number, number] | null): void => {
  pending = { image, mapView };
};

/** The photo set for the next turn, consumed: a second read (a retry, a second render) gets null. */
export const takePendingPhoto = (): PendingPhoto | null => {
  const value = pending;
  pending = null;
  return value;
};

export const clearPendingPhoto = (): void => {
  pending = null;
};
