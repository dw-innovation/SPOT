import React from "react";

import { Button } from "@/components/ui/button";
import { MapService, mapServiceUrl } from "@/lib/mapLinks";
import useMapStore from "@/stores/useMapStore";

type Props = {
  coordinates: [number, number];
  /** The feature's OSM tags: a named place opens as itself in Google Maps. */
  tags?: Record<string, unknown>;
};

const SERVICES: MapService[] = ["Google", "Bing", "Yandex"];

const MapServiceButtons = ({ coordinates, tags }: Props) => {
  const mapZoom = useMapStore((state) => state.mapZoom);

  const handleOpen = (service: MapService) => {
    const [lat, lng] = coordinates;
    window.open(mapServiceUrl(service, { lat, lng, zoom: mapZoom, tags }), "_blank");
  };

  return (
    <div className="flex gap-2 w-full">
      {SERVICES.map((service) => (
        <Button
          onClick={() => handleOpen(service)}
          key={service}
          variant={"secondary"}
          className="flex-1"
        >
          {service}
        </Button>
      ))}
    </div>
  );
};

export default MapServiceButtons;
