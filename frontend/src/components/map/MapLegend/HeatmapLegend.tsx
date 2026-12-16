import React from "react";

import { Checkbox } from "@/components/ui/checkbox";
import { trackAction } from "@/lib/utils";
import useResultsStore from "@/stores/useResultsStore";

const HeatmapLegend = () => {
  const show = useResultsStore((state) => state.showHeatmap);
  const toggle = useResultsStore((state) => state.toggleHeatmap);
  return (
    <div className="flex items-center space-x-2">
      <Checkbox
        id="heatmapLegend"
        checked={show}
        onCheckedChange={() => {
          if (show) trackAction("click", "heatmap", "off");
          else trackAction("click", "heatmap", "on");
          toggle();
        }}
      />
      <label htmlFor="heatmapLegend" className="text-sm leading-none select-none">
        Density of results
      </label>
    </div>
  );
};

export default HeatmapLegend;
