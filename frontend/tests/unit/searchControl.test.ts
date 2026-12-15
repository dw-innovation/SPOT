import { readFileSync } from "node:fs";
import path from "node:path";

import { QueryClient } from "@tanstack/react-query";
import { beforeEach, describe, expect, it } from "vitest";

import { initialSpotQuery } from "@/lib/const/spotQuery";
import {
  chatTurnSignal,
  currentRun,
  isCurrentRun,
  isStopped,
  startNewChat,
  stopSearch,
} from "@/lib/searchControl";
import useChatStore from "@/stores/useChatStore";
import useGlobalStore from "@/stores/useGlobalStore";
import useResultsStore from "@/stores/useResultsStore";
import useSpotQueryStore from "@/stores/useSpotQueryStore";
import { ChatQuery } from "@/types/chatQuery";
import { SpotQuery } from "@/types/spotQuery";

// The user's demo test, 30 Nov 2026: "New search" left the old search behind (a running request wrote it back,
// and the next message was sent with it), and a running search could not be stopped.

const source = (file: string) => readFileSync(path.join(__dirname, "..", "..", "src", file), "utf8");

const oldSearch: SpotQuery = {
  area: { type: "area", value: "Köln" },
  nodes: [{ id: 0, name: "bar", type: "nwr", filters: [] }],
  edges: [],
} as unknown as SpotQuery;

const oldChatQuery = { area: { type: "area", value: "Köln" }, entities: [], relations: [] } as unknown as ChatQuery;

/** A query whose fetch only ends when its signal is aborted. */
const hangingQuery = (client: QueryClient, queryKey: unknown[]) => {
  let seen: AbortSignal | undefined;
  const done = client
    .fetchQuery({
      queryKey,
      queryFn: ({ signal }) =>
        new Promise((_resolve, reject) => {
          seen = signal;
          signal.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")));
        }),
    })
    .catch((e) => e);
  return { signal: () => seen, done };
};

beforeEach(() => {
  useChatStore.getState().reset();
  useResultsStore.getState().clearGeoJSON();
  useSpotQueryStore.getState().setSpotQuery(oldSearch);
  useSpotQueryStore.getState().setNaturaLanguageSentence("bars in cologne");
  useChatStore.getState().setChat(
    [
      { role: "user", content: "bars in cologne" },
      { role: "assistant", content: "Searching bars in Köln." },
    ],
    oldChatQuery
  );
  useResultsStore.setState({ geoJSON: { type: "FeatureCollection", features: [] } as never });
  useGlobalStore.getState().goToStep("mapQuery");
  useGlobalStore.getState().setSearchActive(true);
});

describe("stopping a search", () => {
  it("aborts the OSM query and the first message's analysis, and ends the search", async () => {
    const client = new QueryClient();
    const osm = hangingQuery(client, ["osmData", JSON.stringify(oldSearch)]);
    const nlp = hangingQuery(client, ["transformNLToSpotQuery", "bars in cologne"]);
    await Promise.resolve();
    stopSearch(client);
    expect(isStopped(await osm.done)).toBe(true);
    expect(isStopped(await nlp.done)).toBe(true);
    expect(osm.signal()?.aborted).toBe(true);
    expect(nlp.signal()?.aborted).toBe(true);
    expect(useGlobalStore.getState().searchActive).toBe(false);
  });

  it("aborts a chat turn and drops an answer that still arrives", () => {
    const started = currentRun();
    const signal = chatTurnSignal();
    stopSearch(new QueryClient());
    expect(signal.aborted).toBe(true);
    expect(isCurrentRun(started)).toBe(false);
    expect(isStopped(new DOMException("aborted", "AbortError"))).toBe(true);
    expect(isStopped(new Error("timeout"))).toBe(false);
  });

  it("keeps the conversation and says the search was stopped when the map query was running", () => {
    stopSearch(new QueryClient());
    expect(useChatStore.getState().history).toHaveLength(2);
    expect(useChatStore.getState().notice).toMatch(/Search stopped/);
  });

  it("the status box has the X, and late answers are checked against the run", () => {
    expect(source("components/QueryPanel/SearchStatusBar.tsx")).toMatch(/onStop=\{stop\}/);
    const chat = source("components/QueryPanel/ChatPanel.tsx");
    expect(chat).toMatch(/onSuccess: async \(data, sent, started\) => \{\s*if \(!isCurrentRun\(started\)\) return;/);
    expect(chat).toMatch(/signal: chatTurnSignal\(\)/);
    const first = source(
      "components/InputStepper/NaturalLanguageTransformationStep/NaturalLanguageTransformationStep.tsx"
    );
    expect(first).toMatch(/\.then\(\(\) => \{\s*if \(!isCurrentRun\(started\)\) return;/);
  });
});

describe("a new chat forgets the old search", () => {
  it("clears the conversation, the query, the sentence and the results", () => {
    const client = new QueryClient();
    client.setQueryData(["osmData", JSON.stringify(oldSearch)], { results: { features: [] } });
    const started = currentRun();
    startNewChat(client);
    const chat = useChatStore.getState();
    expect(chat.history).toEqual([]);
    expect(chat.chatQuery).toBeNull();
    expect(chat.notice).toBeNull();
    expect(useSpotQueryStore.getState().spotQuery).toEqual(initialSpotQuery);
    expect(useSpotQueryStore.getState().naturalLanguageSentence).toBe("");
    expect(useResultsStore.getState().geoJSON).toBeNull();
    expect(useGlobalStore.getState().searchActive).toBe(false);
    expect(client.getQueryData(["osmData", JSON.stringify(oldSearch)])).toBeUndefined();
    expect(isCurrentRun(started)).toBe(false);
  });

  it("asks before it discards the search", () => {
    const chat = source("components/QueryPanel/ChatPanel.tsx");
    expect(chat).toMatch(/onClick=\{\(\) => setConfirmingNewChat\(true\)\}/);
    expect(chat).toMatch(/Start a new search\?/);
  });
});
