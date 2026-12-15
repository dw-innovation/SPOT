"use client";

import { LocateFixedIcon } from "lucide-react";
import React, { useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { nearMeBounds } from "@/lib/interface36";
import useDisableMapInteraction from "@/stores/useDisableMapInteraction";
import useMapStore from "@/stores/useMapStore";

/**
 * "Near me": the browser asks for the position (only after this click), and the map moves to
 * about one kilometre around it. "Near me" in a search still means the visible map, so the next search
 * is there. The position is used in the page only: it is not sent anywhere.
 */
const NearMeButton = () => {
  const ref = useRef<HTMLButtonElement>(null);
  useDisableMapInteraction(ref);
  const setBounds = useMapStore((state) => state.setBounds);
  const [message, setMessage] = useState<string | null>(null);

  const locate = () => {
    if (!navigator.geolocation) {
      setMessage("Your browser cannot tell where you are.");
      return;
    }
    setMessage(null);
    navigator.geolocation.getCurrentPosition(
      ({ coords }) => setBounds(nearMeBounds(coords.latitude, coords.longitude)),
      () => setMessage("The position was not shared."),
      // Give up after 10 s; a position up to a minute old is good enough.
      { timeout: 10_000, maximumAge: 60_000 }
    );
  };

  return (
    <div className="flex flex-col items-end gap-1 mt-2">
      <Button
        ref={ref}
        onClick={locate}
        size={"fit"}
        aria-label="Show my position"
        title="Show my position"
        className="flex items-center justify-center w-5 leading-none shadow-lg aspect-square"
      >
        <LocateFixedIcon className="w-4 h-4" />
      </Button>
      {message && (
        <p role="status" className="px-2 py-1 text-xs bg-white rounded shadow">
          {message}
        </p>
      )}
    </div>
  );
};

export default NearMeButton;
