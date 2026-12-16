import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import ImageChips from "@/components/QueryPanel/ImageChips";
import PhotoAttach from "@/components/QueryPanel/PhotoAttach";
import { IMAGE_PICK_MESSAGE, toggleInSearch } from "@/lib/imageObjects";
import { chatMapView, searchBox } from "@/lib/mapBounds";
import { PhotoTooLargeError, sized } from "@/lib/photoUpload";

describe("the attach button and the chips render without the chat server's health answer", () => {
  it("PhotoAttach renders nothing when the chat server has photo search off", () => {
    const html = renderToStaticMarkup(
      React.createElement(PhotoAttach, {
        imageUploadEnabled: false,
        photo: null,
        onPhoto: () => undefined,
        onClear: () => undefined,
      })
    );
    expect(html).toBe("");
  });

  it("PhotoAttach shows the attach control when photo search is on", () => {
    const html = renderToStaticMarkup(
      React.createElement(PhotoAttach, {
        imageUploadEnabled: true,
        photo: null,
        onPhoto: () => undefined,
        onClear: () => undefined,
      })
    );
    expect(html).toContain("Attach a photo");
  });

  it("ImageChips renders one chip per object, marking those in the search", () => {
    const html = renderToStaticMarkup(
      React.createElement(ImageChips, {
        objects: [
          { name: "church", bundle: "church", key: true, in_search: true },
          { name: "bar", bundle: "bar", key: false, in_search: false },
        ],
        onToggle: () => undefined,
      })
    );
    expect(html).toContain("church");
    expect(html).toContain("bar");
    expect(html).toContain('aria-pressed="true"');
    expect(html).toContain('aria-pressed="false"');
  });

  it("ImageChips renders nothing for an empty list", () => {
    expect(renderToStaticMarkup(React.createElement(ImageChips, { objects: [], onToggle: () => undefined }))).toBe("");
  });
});

describe("the objects a photo turn recognises, as chips", () => {
  it("flips one chip's in_search, the rest unchanged", () => {
    const objects = [
      { name: "church", bundle: "church", key: true, in_search: true },
      { name: "bar", bundle: "bar", key: false, in_search: false },
    ];
    const toggled = toggleInSearch(objects, "bar");
    expect(toggled).toEqual([
      { name: "church", bundle: "church", key: true, in_search: true },
      { name: "bar", bundle: "bar", key: false, in_search: true },
    ]);
    // the original is untouched (a new array, new objects)
    expect(objects[1].in_search).toBe(false);
    expect(IMAGE_PICK_MESSAGE.length).toBeGreaterThan(0);
  });
});

describe("the map's view as the chat API's map_view ([south, west, north, east])", () => {
  it("reorders searchBox's [west, south, east, north]", () => {
    const bounds: [number, number][] = [
      [50.6, 7.0],
      [50.8, 7.2],
    ];
    expect(searchBox(bounds)).toEqual([7.0, 50.6, 7.2, 50.8]);
    expect(chatMapView(bounds)).toEqual([50.6, 7.0, 50.8, 7.2]);
  });

  it("is null for a view the chat API's own box check would refuse (a date-line wrap)", () => {
    const wrapped: [number, number][] = [
      [-20, 170],
      [-10, 190],
    ];
    // searchBox wraps this to [170, -20, -170, -10]: west > east, which images.map_view_box refuses.
    expect(searchBox(wrapped)[0]).toBeGreaterThan(searchBox(wrapped)[2]);
    expect(chatMapView(wrapped)).toBeNull();
  });
});

describe("the browser's downscale keeps the long edge at the cap", () => {
  it("leaves a picture already within the cap alone", () => {
    expect(sized(800, 600, 1024)).toEqual([800, 600]);
  });

  it("scales a larger picture down to the cap on its long edge", () => {
    expect(sized(4000, 3000, 1024)).toEqual([1024, 768]);
    expect(sized(3000, 4000, 1024)).toEqual([768, 1024]);
  });

  it("downscaleForUpload refuses a file above its source cap before decoding it", async () => {
    const { downscaleForUpload } = await import("@/lib/photoUpload");
    const huge = { size: 30 * 1024 * 1024 } as File;
    await expect(downscaleForUpload(huge)).rejects.toBeInstanceOf(PhotoTooLargeError);
  });
});
