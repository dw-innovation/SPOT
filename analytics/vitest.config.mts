import { fileURLToPath } from "node:url";

import { defineConfig } from "vitest/config";

// Unit tests of the dashboard's logic (no browser, no database). `pnpm test`.
export default defineConfig({
  resolve: {
    alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) },
  },
  test: {
    environment: "node",
    include: ["tests/**/*.test.ts"],
  },
});
