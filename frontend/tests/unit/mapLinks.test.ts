import { describe, expect, it } from "vitest";

import { mapServiceUrl, placeQuery } from "@/lib/mapLinks";

const RAMEN = { lat: 52.5251, lng: 13.3694, zoom: 15 };

describe("TF: the Google link opens the place, not a bare coordinate", () => {
  it("searches a named place by name and address around its point", () => {
    const url = mapServiceUrl("Google", {
      ...RAMEN,
      tags: { name: "Ramen Bar", "addr:street": "Invalidenstraße", "addr:housenumber": "1", "addr:city": "Berlin" },
    });
    expect(url).toBe(
      "https://www.google.com/maps/search/Ramen%20Bar%2C%20Invalidenstra%C3%9Fe%201%2C%20Berlin/@52.5251,13.3694,17z"
    );
  });

  it("keeps the coordinate link for a feature without a name", () => {
    expect(mapServiceUrl("Google", { ...RAMEN, tags: { amenity: "bench" } })).toBe(
      "https://www.google.com/maps?q=52.5251,13.3694&z=15"
    );
  });

  it("leaves the Bing and Yandex links as they were", () => {
    expect(mapServiceUrl("Bing", RAMEN)).toContain("cp=52.5251~13.3694");
    expect(mapServiceUrl("Yandex", RAMEN)).toContain("ll=13.3694,52.5251");
  });

  it("builds the query from the name and what address there is", () => {
    expect(placeQuery({ name: " Café Ü " })).toBe("Café Ü");
    expect(placeQuery({ name: "X", "addr:city": "Bonn" })).toBe("X, Bonn");
    expect(placeQuery({ "addr:street": "Main" })).toBe("");
  });
});
