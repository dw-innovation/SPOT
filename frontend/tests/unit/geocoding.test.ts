import { readFileSync } from "node:fs";

import { afterEach, describe, expect, it, vi } from "vitest";

import { fetchAreas } from "@/lib/apiServices";
import { lookupAreas, resetAreaLookupForTests } from "@/lib/areaLookup.server";
import {
  areaCandidates,
  followUpQuery,
  inCountry,
} from "@/lib/geocoding";
import { NominatimPlace } from "@/types/nominatim";

// Recorded Nominatim answers (tests/unit/fixtures/nominatim.json).
const ANSWERS: Record<string, NominatimPlace[]> = JSON.parse(
  readFileSync(new URL("./fixtures/nominatim.json", import.meta.url), "utf8")
).answers;

const recorded = async (q: string) => ANSWERS[q] ?? [];

const countries = (areas: NominatimPlace[]) =>
  areas.map((a) => a.address?.country);

describe("the area picker offers the place the user meant", () => {
  it('finds Athens in Greece for "Athens, Greece" (Nominatim has only a point for it)', async () => {
    const areas = await areaCandidates("Athens, Greece", ANSWERS["Athens, Greece"], recorded);
    expect(areas).toHaveLength(1);
    expect(areas[0].display_name).toMatch(/^Municipality of Athens,.*Greece$/);
    expect(["Polygon", "MultiPolygon"]).toContain(areas[0].geojson.type);
  });

  it('puts Athens in Greece first for "Athens", then the other places of that name', async () => {
    const areas = await areaCandidates("Athens", ANSWERS["Athens"], recorded);
    expect(areas.length).toBeGreaterThan(1);
    expect(countries(areas)[0]).toBe("Greece");
    expect(countries(areas).slice(1)).toContain("United States");
  });

  it("keeps only the country a name ends with", async () => {
    const all = await areaCandidates("Bonn", ANSWERS["Bonn"], recorded);
    expect(countries(all)).toEqual(["Germany", "France"]);
    expect(countries(inCountry("Bonn, Germany", all))).toEqual(["Germany"]);
    expect(countries(inCountry("Bonn, DE", all))).toEqual(["Germany"]);
    // A last part that is no candidate's country (a district, a state) keeps them all.
    expect(inCountry("Bonn, Nordrhein", all)).toHaveLength(2);
  });

  it("asks once more only for a settlement point ranked above every outline", async () => {
    const search = vi.fn(recorded);
    await areaCandidates("Bonn", ANSWERS["Bonn"], search);
    expect(search).not.toHaveBeenCalled();
    await areaCandidates("Athens", ANSWERS["Athens"], search);
    expect(search).toHaveBeenCalledTimes(1);
    expect(search).toHaveBeenCalledWith("Municipality of Athens, Greece");
  });

  it("drops an outline from the second lookup that does not contain the point", async () => {
    const elsewhere = async () => ANSWERS["Bonn"];
    const areas = await areaCandidates("Athens, Greece", ANSWERS["Athens, Greece"], elsewhere);
    expect(areas).toEqual([]);
  });

  it("builds the second lookup from the address, skipping the name and the postcode", () => {
    const [athens] = ANSWERS["Athens, Greece"];
    expect(followUpQuery(athens)).toBe("Municipality of Athens, Greece");
    expect(followUpQuery({ ...athens, class: "railway", type: "station" })).toBeNull();
    expect(followUpQuery(ANSWERS["Bonn"][0])).toBeNull(); // already an outline
    expect(followUpQuery({ ...athens, display_name: "Athens, Greece" })).toBeNull();
  });

  it("does not lose the first answers when the second lookup fails", async () => {
    const failing = async () => {
      throw new Error("offline");
    };
    const areas = await areaCandidates("Athens", ANSWERS["Athens"], failing);
    expect(countries(areas)).not.toContain("Greece");
    expect(areas.length).toBe(3);
  });
});

describe("fetchAreas asks Nominatim with the address details", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  it("sends addressdetails=1 and makes the second lookup", async () => {
    resetAreaLookupForTests();
    vi.stubEnv("NEXT_PUBLIC_NOMINATIM_API", "https://nominatim.example/search");
    const urls: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) => {
        // The browser asks the app's server, which asks Nominatim.
        if (url.startsWith("/api/areas")) {
          const asked = new URL(url, "http://app.example").searchParams.get("q") ?? "";
          return Response.json(await lookupAreas(asked, { sleep: async () => undefined }));
        }
        urls.push(url);
        const q = new URL(url).searchParams.get("q") ?? "";
        return new Response(JSON.stringify(ANSWERS[q] ?? []), { status: 200 });
      })
    );
    const areas = await fetchAreas("Athens, Greece", 0);
    expect(areas[0].address?.country).toBe("Greece");
    expect(urls).toHaveLength(2);
    for (const url of urls) {
      const params = new URL(url).searchParams;
      expect(params.get("addressdetails")).toBe("1");
      expect(params.get("polygon_geojson")).toBe("1");
    }
  });
});
