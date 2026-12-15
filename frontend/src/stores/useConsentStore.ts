import { create } from "zustand";

// The user's agreement to store what they type (lib/consent.ts). The server
// holds it by user id; this store only mirrors it. `agreed` null means not
// answered yet, and no message is sent before an answer.

type ConsentStore = {
  agreed: boolean | null;
  /** "idle" before the first read, "ready" once the answer is known (or known to be missing). */
  status: "idle" | "loading" | "ready";
  /** An answer given before sign-in: stored as soon as the server accepts it. */
  pending: boolean | null;
  error: string | null;
  /** The stored agreement was to an older wording: asked again. */
  wordingChanged: boolean;
  load: () => Promise<void>;
  /** Resolves false when the answer could not be saved (the page shows the earlier one again). */
  answer: (agreed: boolean) => Promise<boolean>;
};

export const NOT_SAVED = "Your answer could not be saved. Please try again.";
/** A withdrawal that failed: said plainly, since storing goes on. */
export const WITHDRAWAL_NOT_SAVED =
  "Your answer could not be saved, so SPOT still stores what you type. Please try again.";

const post = async (agreed: boolean) =>
  fetch("/api/consent", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ agreed }),
  });

const useConsentStore = create<ConsentStore>((set, get) => ({
  agreed: null,
  status: "idle",
  pending: null,
  error: null,
  wordingChanged: false,
  load: async () => {
    if (get().status === "loading") return;
    set({ status: "loading" });
    try {
      const { pending } = get();
      if (pending !== null) {
        const sent = await post(pending);
        if (sent.ok) {
          set({ agreed: pending, pending: null, status: "ready", error: null });
          return;
        }
      }
      const response = await fetch("/api/consent");
      if (!response.ok) {
        // Not signed in: an answer given meanwhile stays pending.
        set({ status: "ready", agreed: get().pending });
        return;
      }
      const data = await response.json();
      set({
        agreed: typeof data.agreed === "boolean" ? data.agreed : null,
        wordingChanged: data.wordingChanged === true,
        status: "ready",
        error: null,
      });
    } catch {
      set({ status: "ready" });
    }
  },
  answer: async (agreed) => {
    const before = get().agreed;
    // Shown at once; the server's answer follows. Meanwhile a withdrawal
    // already counts: every request sends "no" (apiServices), so a message
    // sent while it saves is not stored with text.
    set({ agreed, error: null });
    try {
      const response = await post(agreed);
      // Not signed in yet: the answer stays pending, and load() sends it after sign-in.
      if (response.status === 401) {
        set({ pending: agreed });
        return true;
      }
      if (!response.ok) throw new Error(String(response.status));
      set({ pending: null, wordingChanged: false });
      return true;
    } catch {
      set({
        agreed: before,
        error: before === true && !agreed ? WITHDRAWAL_NOT_SAVED : NOT_SAVED,
      });
      return false;
    }
  },
}));

export default useConsentStore;
