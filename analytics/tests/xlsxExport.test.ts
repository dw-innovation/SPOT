import * as XLSX from "xlsx";
import { describe, expect, it } from "vitest";

import {
  buildWorkbook,
  LONG_VALUES_SHEET,
  MAX_CELL_CHARS,
  OUTLINES_SHEET,
  PROBLEMS_SHEET,
  workbookBytes,
} from "@/lib/xlsxExport";

// An error record as the frontend wrote them from 15 September 2026 on: the
// search with the whole area outline (invented coordinates).
const ring = (n: number) => Array.from({ length: n }, (_, i) => [7 + i / 1e6, 50.7 + i / 1e6]);
const outline = { type: "Polygon", coordinates: [ring(5_000)] };
const errorRecord = (id: string) => ({
  id,
  date: new Date("2026-09-20T10:00:00Z"),
  errorType: "noResults",
  severity: "info",
  source: "client",
  prompt: "cafes in a large region",
  spotQuery: { area: { type: "area", value: "Region", geometry: outline }, nodes: [], edges: [] },
});
const prompt = {
  _id: "6710aa",
  timestamp: "2026-09-20 10:00:00",
  imr: { area: { type: "area", value: "Bonn" }, nodes: [{ id: 0, name: "cafe" }] },
  inputSentence: "cafes in Bonn",
  status: "success",
  rawOutput: "x".repeat(70_000),
};

const SHEETS = [
  { name: "Export", header: ["_id", "timestamp", "imr", "inputSentence", "status", "rawOutput"], rows: [prompt], idColumn: "_id", prettyColumns: ["imr"] },
  { name: "Errors", header: ["id", "date", "errorType", "prompt", "spotQuery"], rows: [errorRecord("e1"), errorRecord("e2")], idColumn: "id" },
];

const read = (bytes: Uint8Array) => XLSX.read(bytes, { type: "array" });
const rowsOf = (book: XLSX.WorkBook, name: string) =>
  XLSX.utils.sheet_to_json<unknown[]>(book.Sheets[name], { header: 1 });

describe("the XLSX export works with long outlines and long values", () => {
  it("the old way throws: one cell over 32,767 characters fails the whole file", () => {
    expect(JSON.stringify(errorRecord("e1").spotQuery).length).toBeGreaterThan(MAX_CELL_CHARS);
    const sheet = XLSX.utils.aoa_to_sheet([["spotQuery"], [JSON.stringify(errorRecord("e1").spotQuery)]]);
    const book = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(book, sheet, "Errors");
    expect(() => XLSX.write(book, { type: "array", bookType: "xlsx" })).toThrow(/32767/);
  });

  it("writes the file, every cell within the limit", () => {
    const book = read(workbookBytes(buildWorkbook(SHEETS)));
    expect(book.SheetNames).toEqual(["Export", "Errors", OUTLINES_SHEET, LONG_VALUES_SHEET]);
    for (const name of book.SheetNames) {
      for (const row of rowsOf(book, name)) {
        for (const cell of row) expect(String(cell ?? "").length).toBeLessThanOrEqual(MAX_CELL_CHARS);
      }
    }
  });

  it("summarises the outline in the Errors sheet and keeps it once in Outlines", () => {
    const book = read(workbookBytes(buildWorkbook(SHEETS)));
    const errors = rowsOf(book, "Errors");
    expect(errors[0]).toEqual(["id", "date", "errorType", "prompt", "spotQuery"]);
    expect(errors[1][1]).toBe("2026-09-20T10:00:00.000Z");
    const query = JSON.parse(String(errors[1][4]));
    expect(query.area).toMatchObject({ value: "Region", geometry: { summarised: true, type: "Polygon", points: 5_000 } });
    const hash = query.area.geometry.hash;
    const outlines = rowsOf(book, OUTLINES_SHEET).slice(1);
    // Two records with the same outline: one copy, in parts.
    expect(new Set(outlines.map((row) => row[0]))).toEqual(new Set([hash]));
    const joined = outlines.map((row) => String(row[2])).join("");
    expect(JSON.parse(joined)).toEqual(outline);
  });

  it("cuts other long values with a note and keeps them whole in Long values", () => {
    const book = read(workbookBytes(buildWorkbook(SHEETS)));
    const exportRows = rowsOf(book, "Export");
    expect(String(exportRows[1][5])).toContain('[cut: 70000 characters, in full in "Long values" (Export, 6710aa, rawOutput)]');
    expect(JSON.parse(String(exportRows[1][2]))).toEqual(prompt.imr);
    expect(String(exportRows[1][2])).toContain("\n  "); // the IMR stays indented, as before
    const long = rowsOf(book, LONG_VALUES_SHEET).slice(1);
    expect(long.map((row) => row.slice(0, 4))).toEqual([
      ["Export", "6710aa", "rawOutput", 1],
      ["Export", "6710aa", "rawOutput", 2],
      ["Export", "6710aa", "rawOutput", 3],
    ]);
    expect(long.map((row) => String(row[4])).join("")).toBe(prompt.rawOutput);
  });

  it("a sheet that cannot be built is named in Problems, the others are exported", () => {
    const broken = { get id() { throw new Error("unreadable record"); } };
    const book = read(
      workbookBytes(
        buildWorkbook([SHEETS[0], { name: "Errors", header: ["id"], rows: [broken as never], idColumn: "id" }])
      )
    );
    expect(book.SheetNames).toContain("Export");
    expect(book.SheetNames).not.toContain("Errors");
    expect(rowsOf(book, PROBLEMS_SHEET)[1]).toEqual(["Errors", "unreadable record"]);
  });
});
