import { create } from "zustand";

import { ChatSearchResult } from "@/lib/chatResult";
import { ImageObject, ImageStatus } from "@/lib/imageObjects";
import { CandidateOptions } from "@/lib/interface36";
import { ChatMessage, ChatQuery, ChatRefusal } from "@/types/chatQuery";
import { SpotQuery } from "@/types/spotQuery";

type ChatStoreInterface = {
  /** Turns so far, oldest first; empty while no chat is running. */
  history: ChatMessage[];
  /** The chat API's query from the last turn. */
  chatQuery: ChatQuery | null;
  /** The last turn's refusal: the help card or the closed-chat notice. */
  refusal: ChatRefusal | null;
  /** The language model that answered the last turn (the chat API's `model`), for the note above the chat. */
  model: string | null;
  /** The model's name from the chat API's health, before the first answer names it. */
  setModel: (model: string | null) => void;
  /** SPOT_IMAGE_UPLOAD=on on the chat server (its `/health`'s `image_upload`): the attach button shows only then. */
  imageUploadEnabled: boolean;
  setImageUploadEnabled: (enabled: boolean) => void;
  /** Close tag candidates of the last answer: the buttons under the reply. */
  candidates: CandidateOptions[];
  setCandidates: (candidates: CandidateOptions[]) => void;
  /**
   * SPOT_IMAGE_UPLOAD=on: the objects a photo turn recognised, as chips under the chat's reply;
   * sent back with the next turn (API.md, "Photo search"). Empty while no photo has been analysed.
   */
  imageObjects: ImageObject[];
  /** The last photo turn's outcome (`ok`, `need_area`, `limit`, ...); null on a normal turn. */
  imageStatus: ImageStatus;
  setImageObjects: (objects: ImageObject[], status: ImageStatus) => void;
  /** The state before the last chat change, for "Undo". */
  previous: { history: ChatMessage[]; chatQuery: ChatQuery; spotQuery: SpotQuery } | null;
  setPrevious: (previous: ChatStoreInterface["previous"]) => void;
  setChat: (
    history: ChatMessage[],
    chatQuery: ChatQuery,
    refusal?: ChatRefusal | null,
    model?: string | null,
    imageObjects?: ImageObject[],
    imageStatus?: ImageStatus
  ) => void;
  /**
   * Something the search needs to tell the user, shown inline in the panel
   * rather than as a dialog — "no results" is an ordinary outcome of a search,
   * not an error worth interrupting them for.
   */
  notice: string | null;
  setNotice: (notice: string | null) => void;
  /**
   * What the last search of this chat found, with the query it ran for
   * (JSON): sent with the next message only while the query is still that one.
   */
  searchResult: { result: ChatSearchResult; forQuery: string } | null;
  setSearchResult: (result: ChatSearchResult, forQuery: string) => void;
  reset: () => void;
};

const useChatStore = create<ChatStoreInterface>((set) => ({
  history: [],
  chatQuery: null,
  refusal: null,
  model: null,
  setModel: (model) => set((state) => ({ model: model ?? state.model })),
  imageUploadEnabled: false,
  setImageUploadEnabled: (imageUploadEnabled) => set({ imageUploadEnabled }),
  candidates: [],
  setCandidates: (candidates) => set({ candidates }),
  imageObjects: [],
  imageStatus: null,
  setImageObjects: (imageObjects, imageStatus) => set({ imageObjects, imageStatus }),
  previous: null,
  setPrevious: (previous) => set({ previous }),
  // the model stays known across turns and new searches: it is a fact about the service
  setChat: (history, chatQuery, refusal = null, model = null, imageObjects = [], imageStatus = null) =>
    set((state) => ({
      history, chatQuery, refusal, notice: null, model: model ?? state.model, imageObjects, imageStatus,
    })),
  notice: null,
  setNotice: (notice) => set({ notice }),
  searchResult: null,
  setSearchResult: (result, forQuery) => set({ searchResult: { result, forQuery } }),
  reset: () =>
    set({
      history: [], chatQuery: null, refusal: null, notice: null, searchResult: null, candidates: [],
      previous: null, imageObjects: [], imageStatus: null,
    }),
}));

export default useChatStore;
