"use client";
import React from "react";

import { isFlexibleArea } from "@/lib/areaResolve";
import useSpotQueryStore from "@/stores/useSpotQueryStore";

import FlexibleArea from "./FlexibleArea";
import NamedArea from "./NamedArea";

const AreaSelector = () => {
  const area = useSpotQueryStore((state) => state.spotQuery.area);
  return <div className="flex-1 w-full">{isFlexibleArea(area) ? <FlexibleArea /> : <NamedArea />}</div>;
};

export default AreaSelector;
