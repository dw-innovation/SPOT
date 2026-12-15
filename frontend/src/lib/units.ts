// Lengths as the query API reads them (kid2-spot-osm-query-api
// app/lib/utils.py, `parse_length` and `LENGTH_UNITS`), so the editor and
// the API agree on what "1,5 km" or "200 metres" is. Keep the two in step:
// tests/unit/lengthVectors.test.ts runs the query API's shared test vectors
// (a copy in tests/unit/fixtures/length_vectors.v1.json) against this file.

/** Metres per unit, by the unit as written (lower case). No unit is metres. */
export const LENGTH_UNITS: Readonly<Record<string, number>> = {
  m: 1, meter: 1, meters: 1, metre: 1, metres: 1,
  km: 1000, kilometer: 1000, kilometers: 1000, kilometre: 1000, kilometres: 1000,
  cm: 0.01, centimeter: 0.01, centimeters: 0.01, centimetre: 0.01, centimetres: 0.01,
  mm: 0.001, millimeter: 0.001, millimeters: 0.001, millimetre: 0.001, millimetres: 0.001,
  ft: 0.3048, foot: 0.3048, feet: 0.3048, "'": 0.3048, "′": 0.3048,
  in: 0.0254, inch: 0.0254, inches: 0.0254, '"': 0.0254, "″": 0.0254,
  yd: 0.9144, yard: 0.9144, yards: 0.9144,
  mi: 1609.344, mile: 1609.344, miles: 1609.344,
  nmi: 1852, "nautical mile": 1852, "nautical miles": 1852,
};

// Sign (also the Unicode minus), a number that may hold , or . marks, then the unit text.
const QUANTITY =
  /^\s*([-+−]?)\s*(\d+(?:[.,]\d+)*|[.,]\d+)\s*(\D.*?)?\s*$/;
const FEET_INCHES =
  /^\s*(\d+)\s*['′]\s*(\d+(?:\.\d+)?)\s*["″]\s*$/;

const isThousandsGroups = (groups: string[]): boolean =>
  groups[0].length >= 1 &&
  groups[0].length <= 3 &&
  groups.slice(1).every((group) => group.length === 3);

/**
 * The number in "1,5", "1,100", "1.000,5", "12,345,678" or ".5", else null.
 * A comma is a decimal comma unless every group after it has three digits
 * and the first group is not "0"; with both marks the last one is the
 * decimal mark; a single "." is always a decimal point.
 */
export const readNumber = (text: string): number | null => {
  if (text.includes(",") && text.includes(".")) {
    const decimal = text.lastIndexOf(",") > text.lastIndexOf(".") ? "," : ".";
    const thousands = decimal === "," ? "." : ",";
    const cut = text.lastIndexOf(decimal);
    const whole = text.slice(0, cut);
    const groups = whole.split(thousands);
    if (whole.includes(decimal) || !isThousandsGroups(groups)) return null;
    return parseFloat(`${groups.join("")}.${text.slice(cut + 1)}`);
  }
  for (const mark of [",", "."]) {
    if (!text.includes(mark)) continue;
    const groups = text.split(mark);
    const thousands = isThousandsGroups(groups) && groups[0] !== "0";
    if (groups.length === 2 && !(mark === "," && thousands)) {
      return parseFloat(`${groups[0]}.${groups[1]}`);
    }
    return thousands ? parseFloat(groups.join("")) : null;
  }
  return parseFloat(text);
};

/**
 * A length in metres from a value such as "1,5 km", "200 metres", "50 feet",
 * "6'5\"" or 100; null when it is not a number with a known unit (a travel
 * time, "about 200 m", a negative length). Never throws, so a component can
 * call it while rendering.
 */
export const parseLength = (value: unknown): number | null => {
  if (typeof value === "number") {
    return Number.isFinite(value) && value >= 0 ? value : null;
  }
  if (typeof value !== "string") return null;

  const feetInches = FEET_INCHES.exec(value);
  if (feetInches) {
    return (
      parseFloat(feetInches[1]) * 0.3048 + parseFloat(feetInches[2]) * 0.0254
    );
  }

  const match = QUANTITY.exec(value);
  if (!match) return null;
  const number = readNumber(match[2]);
  if (number === null || Number.isNaN(number)) return null;
  if (match[1] === "-" || match[1] === "−") return null;

  let unit = (match[3] ?? "").toLowerCase().split(/\s+/).filter(Boolean).join(" ");
  // A trailing dot is an abbreviation ("km."); ' and " are units themselves and stay.
  if (unit !== "'" && unit !== '"') unit = unit.replace(/\.+$/, "");
  if (!unit) return number;
  const metresPerUnit = LENGTH_UNITS[unit];
  return metresPerUnit === undefined ? null : number * metresPerUnit;
};
