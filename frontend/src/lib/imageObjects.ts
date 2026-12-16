// The chat API's photo-search objects (API.md, "Photo search"): what the model recognised in an
// attached photo, as chips the user can pick from. The shape mirrors the chat API's `ImageObject`
// (name, bundle, key, in_search) exactly, so no translation is needed on the wire.

export type ImageObject = {
  name: string;
  bundle: string;
  key: boolean;
  in_search: boolean;
};

/** A photo turn's outcome (the chat API's `image_status`); null on a normal turn. */
export type ImageStatus = "ok" | "need_area" | "nothing" | "limit" | "failed" | "link" | "picks" | null;

/** Flips one object's `in_search`, the rest unchanged (a tapped chip). */
export const toggleInSearch = (objects: ImageObject[], name: string): ImageObject[] =>
  objects.map((o) => (o.name === name ? { ...o, in_search: !o.in_search } : o));

/**
 * The message sent with a chip tap: a normal chat turn whose `image_objects` differ from the
 * query, which the chat API reads as the user's picks (`picks_turn`) and rebuilds the search
 * from. The text itself only has to be non-empty; the chat API's own reply replaces it in the
 * conversation.
 */
export const IMAGE_PICK_MESSAGE = "Update the search with the objects I picked from the photo.";
