import * as XLSX from "xlsx";

// The workbook of the XLSX export (INF7).
//
// Excel and the xlsx library refuse a cell of more than 32,767 characters, and
// one such cell made the whole export throw. The Errors sheet added on 15
// September 2026 wrote each error's search with its area outline into one
// cell, so every export of a period from 16 September 2026 on failed. Now:
// - an area outline is summarised in its cell (type, box, points, hash) and
//   written once per hash, in parts, into the sheet "Outlines";
// - any other value longer than a cell takes is cut, with a note, and written
//   in full, in parts, into the sheet "Long values";
// - each sheet is built on its own: one that fails is replaced by a note in
//   the sheet "Problems", and the others are still exported.

/** The most characters a cell takes (Excel's limit). */
export const MAX_CELL_CHARS = 32_767;
/** Where a long value is cut, leaving room for the note after it. */
export const PART_CHARS = 32_000;

export const OUTLINES_SHEET = "Outlines";
export const LONG_VALUES_SHEET = "Long values";
export const PROBLEMS_SHEET = "Problems";

export type SheetSpec = {
  name: string;
  header: string[];
  /** One object per row; values are read by the header's names. */
  rows: Record<string, unknown>[];
  /** The column that names a row in "Long values" (e.g. "_id", "id"). */
  idColumn: string;
  /** Columns whose objects are written as indented JSON (the IMR, as before). */
  prettyColumns?: string[];
};

type Cell = string | number | boolean;

const fnv1a = (text: string): string => {
  let hash = 0x811c9dc5;
  for (let i = 0; i < text.length; i += 1) {
    hash ^= text.charCodeAt(i);
    hash = Math.imul(hash, 0x01000193);
  }
  return (hash >>> 0).toString(16).padStart(8, "0");
};

const isObject = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

/** Type, box, points and hash of a GeoJSON outline (the frontend's summary, FE13). */
export const summariseOutline = (outline: unknown) => {
  let west = Infinity;
  let south = Infinity;
  let east = -Infinity;
  let north = -Infinity;
  let points = 0;
  const walk = (value: unknown): void => {
    if (
      Array.isArray(value) &&
      value.length >= 2 &&
      typeof value[0] === "number" &&
      typeof value[1] === "number"
    ) {
      west = Math.min(west, value[0]);
      east = Math.max(east, value[0]);
      south = Math.min(south, value[1]);
      north = Math.max(north, value[1]);
      points += 1;
    } else if (Array.isArray(value)) {
      value.forEach(walk);
    } else if (isObject(value)) {
      Object.values(value).forEach(walk);
    }
  };
  walk(outline);
  return {
    summarised: true,
    type: isObject(outline) && typeof outline.type === "string" ? outline.type : null,
    bbox: points ? [west, south, east, north] : null,
    points,
    hash: fnv1a(JSON.stringify(outline) ?? ""),
  };
};

/** Splits a text into parts of PART_CHARS characters. */
export const parts = (text: string): string[] => {
  const out: string[] = [];
  for (let i = 0; i < text.length; i += PART_CHARS) out.push(text.slice(i, i + PART_CHARS));
  return out.length ? out : [""];
};

const asText = (value: unknown, pretty = false): string => {
  if (typeof value === "string") return value;
  if (value instanceof Date) return value.toISOString();
  if (isObject(value) && typeof (value as { toHexString?: unknown }).toHexString === "function") {
    return String(value); // an ObjectId
  }
  try {
    return (pretty ? JSON.stringify(value, null, 2) : JSON.stringify(value)) ?? String(value);
  } catch {
    return String(value);
  }
};

/** Builds the workbook; every cell fits, whatever the records hold. */
export const buildWorkbook = (sheets: SheetSpec[]): XLSX.WorkBook => {
  const workbook = XLSX.utils.book_new();
  const outlines = new Map<string, string>();
  const longValues: Cell[][] = [];
  const problems: Cell[][] = [];

  // A search's area outline: summarised in its cell, kept once in "Outlines".
  const withoutOutline = (value: unknown): unknown => {
    if (!isObject(value) || !isObject(value.area)) return value;
    const geometry = value.area.geometry;
    if (geometry === undefined || geometry === null) return value;
    if (isObject(geometry) && geometry.summarised === true) return value;
    const summary = summariseOutline(geometry);
    if (!outlines.has(summary.hash)) outlines.set(summary.hash, JSON.stringify(geometry));
    return { ...value, area: { ...value.area, geometry: summary } };
  };

  const toCell = (sheet: string, id: string, column: string, value: unknown, pretty: boolean): Cell => {
    if (value === undefined || value === null) return "";
    if (typeof value === "number") return Number.isFinite(value) ? value : String(value);
    if (typeof value === "boolean") return value;
    const text = asText(withoutOutline(value), pretty);
    if (text.length <= MAX_CELL_CHARS) return text;
    parts(text).forEach((part, index) => longValues.push([sheet, id, column, index + 1, part]));
    return `${text.slice(0, PART_CHARS)} … [cut: ${text.length} characters, in full in "${LONG_VALUES_SHEET}" (${sheet}, ${id}, ${column})]`;
  };

  for (const spec of sheets) {
    try {
      const rows = spec.rows.map((row, index) => {
        const id = row[spec.idColumn] !== undefined ? asText(row[spec.idColumn]) : `row ${index + 2}`;
        return spec.header.map((column) =>
          toCell(spec.name, id, column, row[column], spec.prettyColumns?.includes(column) ?? false)
        );
      });
      XLSX.utils.book_append_sheet(workbook, XLSX.utils.aoa_to_sheet([spec.header, ...rows]), spec.name);
    } catch (error) {
      problems.push([spec.name, error instanceof Error ? error.message : String(error)]);
    }
  }

  if (outlines.size) {
    const rows: Cell[][] = [];
    outlines.forEach((json, hash) => parts(json).forEach((part, index) => rows.push([hash, index + 1, part])));
    XLSX.utils.book_append_sheet(
      workbook,
      XLSX.utils.aoa_to_sheet([["hash", "part", "outline (GeoJSON; join the parts in order)"], ...rows]),
      OUTLINES_SHEET
    );
  }
  if (longValues.length) {
    XLSX.utils.book_append_sheet(
      workbook,
      XLSX.utils.aoa_to_sheet([["sheet", "row", "column", "part", "text (join the parts in order)"], ...longValues]),
      LONG_VALUES_SHEET
    );
  }
  if (problems.length) {
    XLSX.utils.book_append_sheet(
      workbook,
      XLSX.utils.aoa_to_sheet([["sheet", "could not be exported because"], ...problems]),
      PROBLEMS_SHEET
    );
  }
  return workbook;
};

/** The workbook as the bytes of an .xlsx file. */
export const workbookBytes = (workbook: XLSX.WorkBook): Uint8Array =>
  new Uint8Array(XLSX.write(workbook, { type: "array", bookType: "xlsx" }));
