import { isCancelledError, QueryClient } from "@tanstack/react-query";

import { initialSpotQuery } from "@/lib/const/spotQuery";
import useChatStore from "@/stores/useChatStore";
import useGlobalStore from "@/stores/useGlobalStore";
import useSpotQueryStore from "@/stores/useSpotQueryStore";

import { clearLastSearch } from "./chat";

/**
 * Stopping a search and starting a new chat (the user's demo test, 30 Nov 2026).
 *
 * Before, "New search" only emptied the conversation: a chat turn or an OSM query still running went on, and
 * when it came back it wrote the old conversation and the old results back, so the next message was sent with
 * the old search. Now every running request is aborted, and an answer that still arrives is dropped: each
 * request remembers the run it belongs to, and stopping starts a new run.
 */

let run = 0;
let chatTurn: AbortController | null = null;

/** The run a request starts in; its answer only counts while `isCurrentRun` says so. */
export const currentRun = () => run;
export const isCurrentRun = (started: number) => started === run;

/** A signal for the next chat turn's fetch; a turn still running is aborted first. */
export const chatTurnSignal = (): AbortSignal => {
  chatTurn?.abort();
  chatTurn = new AbortController();
  return chatTurn.signal;
};

/** Whether an error is a request the user stopped (a fetch abort or react-query's cancel). */
export const isStopped = (error: unknown): boolean => {
  if (isCancelledError(error)) return true;
  // A DOMException is not an Error in every runtime, so only its name is read.
  const name = typeof error === "object" && error !== null ? (error as { name?: unknown }).name : undefined;
  return name === "AbortError";
};

/** The request keys of a search: the first message's analysis and the OSM query. */
const SEARCH_QUERY_KEYS = [["transformNLToSpotQuery"], ["osmData"]];

/**
 * The X in the status box: stops the analysis or the OSM query that is running. The conversation and the search
 * stay as they were before that request; a late answer is dropped.
 */
export const stopSearch = (queryClient: QueryClient) => {
  run += 1;
  chatTurn?.abort();
  chatTurn = null;
  for (const queryKey of SEARCH_QUERY_KEYS) void queryClient.cancelQueries({ queryKey });
  const global = useGlobalStore.getState();
  // Step 3 is the map query, the last of the four steps (see STEP_NAMES in useGlobalStore).
  const wasQueryingMap = global.searchActive && global.currentStep === 3;
  global.setSearchActive(false);
  global.resetSteps();
  if (wasQueryingMap && useChatStore.getState().history.length > 0) {
    useChatStore.getState().setNotice("Search stopped. Send a message to change the search, or start a new one.");
  }
};

/**
 * "New search": stops what is running and forgets the conversation, the search (the query the next message
 * would be sent with), the sentence and the results on the map.
 */
export const startNewChat = (queryClient: QueryClient) => {
  stopSearch(queryClient);
  clearLastSearch();
  useChatStore.getState().reset();
  const spot = useSpotQueryStore.getState();
  spot.setSpotQuery(initialSpotQuery);
  spot.setNaturaLanguageSentence("");
  // A cached answer of the old search must not come back as the answer of a new one.
  for (const queryKey of SEARCH_QUERY_KEYS) queryClient.removeQueries({ queryKey });
};
