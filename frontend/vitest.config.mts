import { fileURLToPath } from "node:url";

import { defineConfig } from "vitest/config";

// Unit tests for the frontend's logic (no browser): query edits, unit
// reading, error mapping. Run with `pnpm test`.
export default defineConfig({
  resolve: {
    alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) },
  },
  test: {
    environment: "node",
    include: ["tests/unit/**/*.test.ts"],
    // the service token is off in the tests unless one turns it on
    env: { SERVICE_AUTH: "off" },
  },
});
