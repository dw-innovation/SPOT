import { FeatureCollection } from "geojson";

import { ResultsSummary } from "@/lib/results";

export type Spot = {
  bbox: number[];
  id: string;
  tags: { name?: string; "addr:street"?: string };
  nodes: string[];
};

export type Set = {
  id: string;
  name: string;
  visible: boolean;
  highlighted: boolean;
  fillColor: string;
  display_name: string;
};
export default interface ResultsStoreInterface {
  geoJSON: FeatureCollection | null;
  /** Counts per set and whether a set was cut at the query API's limit. */
  summary: ResultsSummary | null;
  setSummary: (summary: ResultsSummary | null) => void;
  setGeoJSON: (geoJSON: FeatureCollection) => void;
  clearGeoJSON: () => void;
  sets: Set[];
  setSets: (sets: Set[]) => void;
  clearSets: () => void;
  toggleVisible: (id: string) => void;
  toggleHighlighted: (id: string, state?: boolean) => void;
  spots: Spot[];
  setSpots: (spots: Spot[]) => void;
  clearSpots: () => void;
  searchArea: FeatureCollection | null;
  setSearchArea: (searchArea: FeatureCollection) => void;
  /** The density of the results as a soft layer. */
  showHeatmap: boolean;
  toggleHeatmap: (show?: boolean) => void;
  showSearchArea: boolean;
  toggleSearchArea: (show?: boolean) => void;
  highlightSearchArea: boolean;
  toggleHighlightSearchArea: (highlight?: boolean) => void;
}
