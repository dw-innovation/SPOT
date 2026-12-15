import { isSignal, Signal } from "@/lib/interface36";

// An undo and a hand edit of the search are counted as feedback signals: one
// record with the name and the time, no text. Sent at most once per window, never awaited.
const WINDOW_MS = 5_000;
const last: Partial<Record<Signal, number>> = {};

export const sendSignal = (name: Signal, now: number = Date.now()): boolean => {
  if (typeof window === "undefined" || !isSignal(name)) return false;
  if (last[name] !== undefined && now - (last[name] as number) < WINDOW_MS) return false;
  last[name] = now;
  void fetch("/api/signal", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name }),
    keepalive: true,
  }).catch(() => undefined);
  return true;
};

export const resetSignalsForTests = () => {
  delete last.undo;
  delete last.handEdit;
};
