import { describe, expect, it } from "vitest";

import { FILL_COLORS } from "@/lib/const/colors";
import { assignSetColors, setColor } from "@/lib/setColors";

describe("vanished dots: every result set gets a colour", () => {
  it("gives a follow-up search with new object names a colour for each set", () => {
    const first = ["playground", "school", "river"];
    const before = assignSetColors(first, []).map((fillColor, i) => ({ name: first[i], fillColor }));
    const next = assignSetColors(["playground", "kindergarten", "park", "bench"], before);
    expect(next.every(Boolean)).toBe(true);
    expect(next[0]).toBe(before[0].fillColor); // a set that stays keeps its colour
    expect(new Set(next).size).toBe(4);
  });

  it("repeats the palette for a seventh set instead of leaving it without colour", () => {
    const names = ["a", "b", "c", "d", "e", "f", "g"];
    const colors = assignSetColors(names, []);
    expect(colors.slice(0, 6)).toEqual(FILL_COLORS);
    expect(colors[6]).toBe(FILL_COLORS[0]);
  });

  it("gives the same colours to the same search every time", () => {
    expect(assignSetColors(["cafe", "pharmacy"], [])).toEqual(assignSetColors(["cafe", "pharmacy"], []));
  });

  it("draws a feature of an unknown set with a colour instead of crashing", () => {
    expect(setColor([{ name: "cafe", fillColor: "#123456" }], "cafe")).toBe("#123456");
    expect(setColor([], "cafe")).toBe(FILL_COLORS[0]);
  });
});
