import * as XLSX from "xlsx";
import { describe, expect, it, vi } from "vitest";

import { feedbackRows } from "@/lib/feedbackRows";
import { beforeRequests, countUsersPerDate, mergeCounts, nlpTimestamp, topUsers } from "@/lib/promptStores";

// Invented records in the shapes the frontend and the NLP API write: the chat's `requests` (the user's own
// prompts, the monitor's), the NLP log before `requests` began, a thumb and the comment that belongs to it.
const collections: Record<string, Record<string, unknown>[]> = {
  requests: [
    { _id: "r1", date: new Date("2026-11-30T08:18:00Z"), path: "chat", userId: "u1", status: 200, consent: true, prompt: "cafes in Bonn" },
    { _id: "r2", date: new Date("2026-11-30T09:00:00Z"), path: "chat", userId: "u2", status: 200, consent: false },
    { _id: "r3", date: new Date("2026-11-30T09:05:00Z"), path: "chat", userId: "monitor", status: 200, prompt: "canary" },
  ],
  nlpRequests: [{ _id: "n1", timestamp: "2026-11-01 10:00:00", inputSentence: "old one-shot", username: "KID2-aaaa1" }],
  feedback: [
    { id: "t1", date: new Date("2026-11-30T16:58:47Z"), feedback: { data: { sessionLink: "https://x/s1", feedback: true } }, consent: true },
    { id: "c1", date: new Date("2026-11-30T16:59:11Z"), feedback: { data: { sessionLink: "https://x/s1", text: "great map", feedbackId: "t1" } } },
  ],
  errors: [],
};
const pipelines: Record<string, unknown[][]> = {};
const grouped: Record<string, unknown[]> = {};
vi.mock("@/lib/db", () => ({
  connectToDatabase: async (name: string) => ({
    collection: {
      countDocuments: async () => 0,
      aggregate: (pipeline: Record<string, any>[]) => {
        (pipelines[name] ??= []).push(pipeline);
        const isFirst = pipeline.some((stage) => stage.$limit === 1);
        const isGroup = pipeline.some((stage) => stage.$group);
        let rows = collections[name] ?? [];
        if (isFirst) rows = rows.slice(0, 1);
        else if (isGroup) rows = (grouped[name] as Record<string, unknown>[]) ?? [];
        else
          for (const stage of pipeline) {
            const nin = stage.$match?.userId?.$nin as unknown[] | undefined;
            if (nin) rows = rows.filter((row) => !nin.includes(row.userId));
            const ne = stage.$match?.username?.$ne;
            if (ne !== undefined) rows = rows.filter((row) => row.username !== ne);
          }
        return { toArray: async () => rows };
      },
    },
  }),
}));

import { exportToXLSX } from "@/actions/exportToXLSX";
import { getPromptsOverTime } from "@/actions/promptsOverTime";
import { getTopUsers } from "@/actions/topUsers";

describe("the prompt stores: requests, and the NLP log before them", () => {
  it("adds counts per date, counts each user once per date and ranks the top users", () => {
    expect(mergeCounts([{ date: "2026-11-02", count: 2 }], [{ date: "2026-11-01", count: 1 }, { date: "2026-11-02", count: 3 }])).toEqual([
      { date: "2026-11-01", count: 1 },
      { date: "2026-11-02", count: 5 },
    ]);
    expect(countUsersPerDate([{ date: "d", user: "a" }], [{ date: "d", user: "a" }, { date: "d", user: "b" }])).toEqual([{ date: "d", count: 2 }]);
    expect(topUsers(1, [{ username: "a", count: 2 }], [{ username: "b", count: 1 }, { username: "a", count: 1 }])).toEqual([{ username: "a", count: 3 }]);
  });

  it("takes the NLP log only before the first requests record", () => {
    expect(nlpTimestamp(new Date("2026-11-29T02:39:10.527Z"))).toBe("2026-11-29 02:39:10");
    expect(beforeRequests(null)).toEqual([]);
    expect(beforeRequests(new Date("2026-11-29T02:39:10Z"))).toEqual([{ $match: { timestamp: { $lt: "2026-11-29 02:39:10" } } }]);
  });

  it("the charts read requests and the NLP log up to the first requests record", async () => {
    grouped.requests = [{ date: "2026-11-30", count: 2 }];
    grouped.nlpRequests = [{ date: "2026-11-01", count: 1 }];
    const prompts = await getPromptsOverTime({ startDate: "2026-11-01T00:00:00Z", endDate: "2026-11-30T23:59:59Z", timeUnit: "day" });
    expect(prompts).toEqual([{ date: "2026-11-01", count: 1 }, { date: "2026-11-30", count: 2 }]);
    const nlp = JSON.stringify(pipelines.nlpRequests.at(-1));
    expect(nlp).toContain('"$lt":"2026-11-30 08:18:00"');
    expect(JSON.stringify(pipelines.requests[0])).toContain('"$nin":["monitor"]');

    grouped.requests = [{ username: "u1", count: 4 }];
    grouped.nlpRequests = [{ username: "KID2-aaaa1", count: 1 }];
    expect(await getTopUsers({})).toEqual([{ username: "u1", count: 4 }, { username: "KID2-aaaa1", count: 1 }]);
  });
});

describe("the XLSX holds what users did in the app and their feedback", () => {
  it("has a Requests sheet without the monitor and a Feedback sheet with each comment's thumb", async () => {
    const book = XLSX.read(await exportToXLSX({}), { type: "array" });
    const requests = XLSX.utils.sheet_to_json<Record<string, string>>(book.Sheets.Requests);
    expect(requests.map((row) => row._id)).toEqual(["r1", "r2"]);
    expect(requests[0].prompt).toBe("cafes in Bonn");
    expect(requests[1].prompt ?? "").toBe("");
    const feedback = XLSX.utils.sheet_to_json<Record<string, string>>(book.Sheets.Feedback);
    expect(feedback.map((row) => [row.kind, row.thumbs, row.comment || ""])).toEqual([
      ["thumbs", "up", ""],
      ["comment", "up", "great map"],
    ]);
  });

  it("a comment whose thumb is not among the records has no thumb", () => {
    const [row] = feedbackRows([{ id: "c9", feedback: { data: { text: "hm", feedbackId: "gone" } } }]);
    expect(row).toMatchObject({ kind: "comment", thumbs: "", comment: "hm" });
  });
});
