import { describe, expect, it } from "vitest";

import { candidateLabel } from "@/lib/geocoding";
import { NominatimPlace } from "@/types/nominatim";

// The list of places of one name says which is which.

const place = (over: Partial<NominatimPlace>): NominatimPlace =>
  ({
    place_id: 1,
    licence: "",
    osm_type: "relation",
    osm_id: 1,
    lat: "0",
    lon: "0",
    class: "boundary",
    type: "administrative",
    place_rank: 16,
    importance: 0.5,
    addresstype: "city",
    name: "",
    display_name: "",
    boundingbox: ["0", "0", "0", "0"],
    geojson: { type: "Point", coordinates: [0, 0] },
    ...over,
  }) as NominatimPlace;

describe("places of one name are told apart in the list", () => {
  it("labels a candidate with its kind, region and country", () => {
    const paris = place({
      name: "Paris",
      addresstype: "city",
      display_name: "Paris, Ile-de-France, Metropolitan France, France",
      address: { city: "Paris", state: "Ile-de-France", country: "France", country_code: "fr" },
    });
    const texas = place({
      name: "Paris",
      addresstype: "town",
      display_name: "Paris, Lamar County, Texas, United States",
      address: { town: "Paris", county: "Lamar County", state: "Texas", country: "United States" },
    });
    expect(candidateLabel(paris)).toBe("Paris (city), Ile-de-France, France");
    expect(candidateLabel(texas)).toBe("Paris (town), Texas, United States");
    expect(candidateLabel(place({ display_name: "Somewhere, Far" }))).toBe("Somewhere, Far");
  });
});
