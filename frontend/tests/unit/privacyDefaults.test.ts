import { readdirSync, readFileSync, statSync } from "node:fs";
import path from "node:path";

import { afterEach, describe, expect, it, vi } from "vitest";

const SRC = path.join(__dirname, "..", "..", "src");
const source = (file: string) => readFileSync(path.join(SRC, file), "utf8");
const files = (dir: string): string[] =>
  readdirSync(dir).flatMap((name) => {
    const full = path.join(dir, name);
    return statSync(full).isDirectory() ? files(full) : /\.tsx?$/.test(full) ? [full] : [];
  });

describe("Matomo is off by default and never gets what users type", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  it("starts off, and an old stored 'on' (the former default) is reset once", async () => {
    vi.stubGlobal("localStorage", { getItem: () => null, setItem: () => undefined, removeItem: () => undefined });
    const { default: store } = await import("@/stores/usePersistedStore");
    expect(store.getState().trackingEnabled).toBe(false);
    const migrate = store.persist.getOptions().migrate!;
    expect(await migrate({ trackingEnabled: true }, 0)).toMatchObject({ trackingEnabled: false });
    expect(await migrate({ trackingEnabled: true }, 1)).toMatchObject({ trackingEnabled: true });
  });

  it("sends nothing while tracking is off", async () => {
    vi.stubGlobal("localStorage", { getItem: () => null, setItem: () => undefined, removeItem: () => undefined });
    vi.stubEnv("NEXT_PUBLIC_MATOMO_URL", "https://matomo.example/matomo.php");
    const fetch = vi.fn(async () => new Response(""));
    vi.stubGlobal("fetch", fetch);
    const { trackAction } = await import("@/lib/utils");
    await trackAction("chat", "message");
    expect(fetch).not.toHaveBeenCalled();
  });

  it("every event value is a fixed name, never a prompt, a name or a place", () => {
    // the values that are allowed besides string literals: fixed menu, layer and info page names
    const allowed = new Set(["format", "content", "value", "page", "`entity: ${id}`"]);
    const found: string[] = [];
    for (const file of files(SRC)) {
      for (const match of readFileSync(file, "utf8").matchAll(/trackAction\(([^)]*)\)/g)) {
        const args = match[1].split(",").map((a) => a.trim());
        if (args.length < 3 || args[0].startsWith("category")) continue;
        const value = args.slice(2).join(",");
        if (!/^"[^"]*"$/.test(value) && !allowed.has(value)) found.push(`${path.basename(file)}: ${value}`);
      }
    }
    expect(found).toEqual([]);
  });
});

describe("the map names its sources", () => {
  it("has the attribution control on and an attribution for every base map", async () => {
    expect(source("components/map/MapContainer.tsx")).not.toMatch(/attributionControl=\{false\}/);
    const tiles = source("components/map/TileLayer.tsx");
    for (const layer of ["osm", "vector", "satellite"]) {
      expect(tiles).toMatch(new RegExp(`attribution=\\{ATTRIBUTION\\.${layer}\\}`));
    }
    expect(tiles.match(/openstreetmap\.org\/copyright/g)?.length).toBeGreaterThanOrEqual(3);
  });
});

describe("Google Street View loads only when the user opens it", () => {
  it("renders the frame only while the pane is shown", () => {
    expect(source("components/StreetViewPane/StreetViewPane.tsx")).toMatch(/\{showStreetView && \(\s*<iframe/);
  });
});

describe("an error makes no share link", () => {
  it("setError reports without saving a session", () => {
    const store = source("stores/useGlobalStore.ts");
    expect(store).not.toMatch(/saveSessionStores/);
    expect(store).not.toMatch(/sessionLink/);
  });
});
