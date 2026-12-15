import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

import { parseLength, readNumber } from "@/lib/units";

// The editor reads lengths by the query API's rules. The query API owns
// the shared test vectors (kid2-spot-osm-query-api
// app/tests/data/length_vectors.v1.json); tests/unit/fixtures keeps a
// byte-identical copy. The drift check compares the two when the query API is
// checked out next to this repository (or LENGTH_VECTORS_SOURCE is set).
const copyUrl = new URL("./fixtures/length_vectors.v1.json", import.meta.url);
const copy = readFileSync(copyUrl);
const vectors = JSON.parse(copy.toString("utf8")) as {
  lengths: { text: string; metres: number | null }[];
  numbers: { text: string; number: number | null }[];
};
const sourcePath =
  process.env.LENGTH_VECTORS_SOURCE ||
  resolve(
    fileURLToPath(new URL("../../..", import.meta.url)),
    "kid2-spot-osm-query-api/app/tests/data/length_vectors.v1.json"
  );

describe("the query API's length vectors", () => {
  it.skipIf(!existsSync(sourcePath))("the copy is the query API's file", () => {
    expect(copy.equals(readFileSync(sourcePath))).toBe(true);
  });

  it.each(vectors.lengths.map((v) => [v.text, v.metres] as const))(
    "reads %j as %s m",
    (text, metres) => {
      const found = parseLength(text);
      if (metres === null) expect(found).toBeNull();
      else expect(found).toBeCloseTo(metres, 6);
    }
  );

  it.each(vectors.numbers.map((v) => [v.text, v.number] as const))(
    "reads the number %j as %s",
    (text, number) => {
      const found = readNumber(text);
      if (number === null) expect(found).toBeNull();
      else expect(found).toBeCloseTo(number, 9);
    }
  );
});
