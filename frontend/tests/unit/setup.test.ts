import { describe, expect, it } from "vitest";

import { capitalize } from "@/lib/utils";

// Proves the runner resolves the "@/" paths and loads a module with store
// imports outside a browser.
describe("the unit test setup", () => {
  it("imports the app's modules", () => {
    expect(capitalize("tram stop")).toBe("Tram Stop");
  });
});
