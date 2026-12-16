import * as XLSX from "xlsx";
import { describe, expect, it, vi } from "vitest";

// The two collections as the live database holds them since 16 September
// 2026 (invented records): an error with the whole area outline.
const ring = (n: number) => Array.from({ length: n }, (_, i) => [7 + i / 1e6, 50.7 + i / 1e6]);
const collections: Record<string, Record<string, unknown>[]> = {
  nlpRequests: [
    { _id: "a1", timestamp: "2026-09-20 10:00:00", inputSentence: "cafes in Bonn", status: "success", imr: { nodes: [] } },
  ],
  errors: [
    {
      id: "e1",
      date: new Date("2026-09-20T10:00:00Z"),
      errorType: "noResults",
      spotQuery: { area: { type: "area", value: "Region", geometry: { type: "Polygon", coordinates: [ring(5_000)] } } },
    },
  ],
};
const pipelines: Record<string, unknown[]> = {};
let demoCount = 0;
vi.mock("@/lib/db", () => ({
  connectToDatabase: async (name: string) => ({
    collection: {
      countDocuments: async () => demoCount,
      aggregate: (pipeline: unknown[]) => {
        pipelines[name] = pipeline;
        return { toArray: async () => collections[name] ?? [] };
      },
    },
  }),
}));

import { exportToXLSX } from "@/actions/exportToXLSX";

describe("exportToXLSX answers for a period with records from 16 September 2026", () => {
  it("returns the file instead of failing", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const bytes = await exportToXLSX({ startDate: "2026-09-16T00:00:00Z", endDate: "2026-09-30T00:00:00Z" });
    const book = XLSX.read(bytes, { type: "array" });
    expect(book.SheetNames.slice(0, 5)).toEqual(["Requests", "Feedback", "Export", "Errors", "Outlines"]);
    const errors = XLSX.utils.sheet_to_json<Record<string, string>>(book.Sheets.Errors);
    expect(JSON.parse(errors[0].spotQuery).area.geometry).toMatchObject({ summarised: true, points: 5_000 });
  });
});

describe("the downloads say DEMO DATA when the database holds demo records", () => {
  it("adds a Notice sheet first and a demo column; with no demo records there is no Notice sheet", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    demoCount = 2;
    const book = XLSX.read(await exportToXLSX({}), { type: "array" });
    expect(book.SheetNames[0]).toBe("Notice");
    expect(JSON.stringify(XLSX.utils.sheet_to_json(book.Sheets.Notice))).toContain("DEMO DATA");
    expect(String(XLSX.utils.sheet_to_json(book.Sheets.Export, { header: 1 })[0])).toContain("demo");
    demoCount = 0;
    expect(XLSX.read(await exportToXLSX({}), { type: "array" }).SheetNames).not.toContain("Notice");
  });
});
