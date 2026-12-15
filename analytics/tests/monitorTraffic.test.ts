import * as XLSX from "xlsx";
import { describe, expect, it, vi } from "vitest";

// Invented records: two real-looking ones and the monitor's. The fake collection applies the
// {field: {$ne: value}} $match stages of a pipeline, which is all the exports ask for here.
const collections: Record<string, Record<string, unknown>[]> = {
  nlpRequests: [
    { _id: "a1", timestamp: "2026-09-20 10:00:00", inputSentence: "cafes in Bonn", status: "success", username: "KID2-aaaa1" },
    { _id: "a2", timestamp: "2026-09-20 10:05:00", inputSentence: "cinemas in Koeln", status: "success", username: "monitor" },
    { _id: "a3", timestamp: "2026-09-20 10:10:00", inputSentence: "libraries in Bonn", status: "success" },
  ],
  errors: [
    { id: "e1", date: new Date("2026-09-20T10:00:00Z"), errorType: "noResults", userId: "KID2-aaaa1" },
    { id: "e2", date: new Date("2026-09-20T10:01:00Z"), errorType: "noResults", userId: "monitor" },
  ],
};
vi.mock("@/lib/db", () => ({
  connectToDatabase: async (name: string) => ({
    collection: {
      countDocuments: async () => 0,
      aggregate: (pipeline: Record<string, any>[]) => {
        let rows = collections[name];
        for (const stage of pipeline) {
          const match = stage.$match as Record<string, { $ne?: unknown }> | undefined;
          if (!match) continue;
          for (const [field, condition] of Object.entries(match)) {
            if (condition && "$ne" in condition) rows = rows.filter((row) => row[field] !== condition.$ne);
          }
        }
        return { toArray: async () => rows };
      },
    },
  }),
}));

import { exportToCSV } from "@/actions/exportToCSV";
import { exportToXLSX } from "@/actions/exportToXLSX";

describe("the analytics exports leave the monitor's traffic out", () => {
  it("the XLSX export drops the monitor's requests and errors and keeps the others", async () => {
    const bytes = await exportToXLSX({});
    const book = XLSX.read(bytes, { type: "array" });
    const requests = XLSX.utils.sheet_to_json<Record<string, string>>(book.Sheets.Export);
    expect(requests.map((row) => row._id)).toEqual(["a1", "a3"]);
    const errors = XLSX.utils.sheet_to_json<Record<string, string>>(book.Sheets.Errors);
    expect(errors.map((row) => row.id)).toEqual(["e1"]);
  });

  it("the CSV export drops the monitor's requests", async () => {
    const csv = await exportToCSV({});
    expect(csv).toContain("cafes in Bonn");
    expect(csv).toContain("libraries in Bonn");
    expect(csv).not.toContain("cinemas in Koeln");
  });
});
