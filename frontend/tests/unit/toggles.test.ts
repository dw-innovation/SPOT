import { describe, expect, it } from "vitest";

import { searchDisabled } from "@/lib/promptInput";
import useCustomSearchAreaStore from "@/stores/useCustomSearchAreaStore";
import useResultsStore from "@/stores/useResultsStore";
import useStreetViewStore from "@/stores/useStreetViewStore";

describe("toggles switch off when told to", () => {
  it("closes a closed Street View pane instead of opening it", () => {
    useStreetViewStore.setState({ showStreetView: false });
    useStreetViewStore.getState().toggleStreetView(false);
    expect(useStreetViewStore.getState().showStreetView).toBe(false);
    useStreetViewStore.getState().toggleStreetView();
    expect(useStreetViewStore.getState().showStreetView).toBe(true);
  });

  it("hides and un-highlights the search area when told to", () => {
    const store = useResultsStore;
    store.setState({ showSearchArea: false, highlightSearchArea: false });
    store.getState().toggleSearchArea(false);
    store.getState().toggleHighlightSearchArea(false);
    expect(store.getState().showSearchArea).toBe(false);
    expect(store.getState().highlightSearchArea).toBe(false);
    store.getState().toggleHighlightSearchArea(true);
    store.getState().toggleHighlightSearchArea(true);
    expect(store.getState().highlightSearchArea).toBe(true);
  });

  it("sets the custom area's outside flag to false when told to", () => {
    useCustomSearchAreaStore.setState({ customSearchAreaOutsideBBox: false });
    useCustomSearchAreaStore.getState().toggleCustomSearchAreaOutsideBBox(false);
    expect(useCustomSearchAreaStore.getState().customSearchAreaOutsideBBox).toBe(false);
  });
});

describe("the same prompt can be sent twice", () => {
  it("leaves the Search button on for the sentence just searched", () => {
    expect(searchDisabled("cafes in Bonn", false)).toBe(false);
  });

  it("turns it off for an empty input or while a search runs", () => {
    expect(searchDisabled("  ", false)).toBe(true);
    expect(searchDisabled("cafes in Bonn", true)).toBe(true);
  });
});
