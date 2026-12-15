import { describe, expect, it } from "vitest";

import { parseLength } from "@/lib/units";

describe("distances in any spelling of their unit", () => {
  it.each([
    ["200 meters", 200],
    ["200 metres", 200],
    ["200 meter", 200],
    ["2 kilometers", 2000],
    ["2 kilometre", 2000],
    ["1 kilometer", 1000],
    ["300 m", 300],
    ["300m", 300],
    ["1.5 km", 1500],
    ["1,5 km", 1500],
    ["1,100 m", 1100],
    ["50 feet", 15.24],
    ["10 yards", 9.144],
    ["2 miles", 3218.688],
    ["1 mi", 1609.344],
    ["30 cm", 0.3],
    ["250", 250],
    ["2.5", 2.5],
    ["200 M", 200],
  ])("reads %s as %f m", (value, metres) => {
    expect(parseLength(value)).toBeCloseTo(metres, 6);
  });

  it.each(["5 minutes", "about 200 m", "200 furlongs", "", "***any***", "m"])(
    "gives null for %j instead of throwing",
    (value) => {
      expect(() => parseLength(value)).not.toThrow();
      expect(parseLength(value)).toBeNull();
    }
  );
});
