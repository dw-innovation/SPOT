import { describe, expect, it } from "vitest";

import { validateDateRange } from "@/lib/inputValidation";

describe("the test setup", () => {
  it("resolves @/ to src/ and runs the dashboard's logic", () => {
    expect(validateDateRange({ startDate: "2026-11-01", endDate: "2026-11-27" }).success).toBe(true);
    expect(() => validateDateRange({ startDate: "not a date" })).toThrow("Invalid input");
  });
});
