"use client";

import { Cross1Icon, MoveIcon, SizeIcon } from "@radix-ui/react-icons";
import React, { useEffect, useRef, useState } from "react";
import Draggable, { DraggableData, DraggableEvent } from "react-draggable";
import { Resizable } from "react-resizable";

import { cn, createGoogleMapsEmbedUrl } from "@/lib/utils";
import useGlobalStore from "@/stores/useGlobalStore";
import useStreetViewStore from "@/stores/useStreetViewStore";

const StreetViewPane = () => {
  const nodeRef = useRef<HTMLDivElement>(null);
  const [isDragging, setIsDragging] = useState(false);
  const [dragData, setDragData] = useState({ x: 0, y: 0 });
  const [memoizedDragData, setMemoizedDragData] = useState<{
    x: number;
    y: number;
  } | null>(null);
  const isStreetViewFullscreen = useGlobalStore(
    (state) => state.isStreetViewFullscreen
  );
  const toggleStreetViewFullscreen = useGlobalStore(
    (state) => state.toggleStreetViewFullscreen
  );
  const streetViewCoordinates = useStreetViewStore(
    (state) => state.streetViewCoordinates
  );
  const toggleStreetView = useStreetViewStore(
    (state) => state.toggleStreetView
  );
  const showStreetView = useStreetViewStore((state) => state.showStreetView);

  const handleFullscreenClick = () => {
    if (isStreetViewFullscreen) {
      if (memoizedDragData) {
        setDragData(memoizedDragData);
      }
    } else {
      setMemoizedDragData(dragData);
      setDragData({ x: 0, y: 0 });
    }
    toggleStreetViewFullscreen();
  };

  const handleCloseClick = () => {
    toggleStreetViewFullscreen(false);
    toggleStreetView(false);
  };

  const handleDrag = (_: DraggableEvent, data: DraggableData) => {
    setDragData({ x: data.x, y: data.y });
  };

  const handleDragStart = () => setIsDragging(true);
  const handleDragStop = () => setIsDragging(false);

  useEffect(() => {
    return () => toggleStreetViewFullscreen(false);
  }, [toggleStreetViewFullscreen]);

  return (
    <div
      className={cn(
        isStreetViewFullscreen ? "relative" : "absolute bottom-0 right-0"
      )}
    >
      <Draggable
        nodeRef={nodeRef as React.RefObject<HTMLElement>}
        handle=".drag-handle"
        position={dragData}
        onStart={handleDragStart}
        onDrag={handleDrag}
        onStop={handleDragStop}
      >
        <Resizable width={600} height={400}>
          <div
            ref={nodeRef}
            className={cn(
              "rounded-lg bg-white shadow-md cursor-grab",
              isStreetViewFullscreen
                ? "fixed z-[10000] top-0 left-0 w-screen h-screen p-2"
                : "absolute w-[400px] h-[250px] z-[10000] bottom-0 right-0 -translate-x-full -translate-y-full m-4",
              showStreetView ? "block" : "hidden"
            )}
          >
            <div
              className={cn(
                "drag-handle",
                isStreetViewFullscreen && "hidden",
                "flex justify-between px-2 cursor-grab"
              )}
            >
              <div className="flex items-center gap-1">
                <MoveIcon scale={20} />
                <span className="p-2 font-sans font-semibold">
                  Google Street View
                </span>
              </div>
              <div className="flex gap-2">
                <button onClick={handleFullscreenClick} aria-label="Street View full screen" title="Full screen">
                  <SizeIcon scale={20} />
                </button>
                <button onClick={handleCloseClick} aria-label="Close Street View" title="Close">
                  <Cross1Icon scale={20} />
                </button>
              </div>
            </div>
            <div className="relative w-full h-full">
              {/* Only while the pane is open: the hidden frame was always
                  loaded, so Google got a page view, and every clicked place,
                  without the user ever opening Street View. */}
              {showStreetView && (
                <iframe
                  title="Google Street View"
                  src={createGoogleMapsEmbedUrl(streetViewCoordinates)}
                  width="100%"
                  height="100%"
                  loading="lazy"
                  referrerPolicy="strict-origin-when-cross-origin"
                  className={cn(isDragging && "pointer-events-none")}
                />
              )}
            </div>
          </div>
        </Resizable>
      </Draggable>
    </div>
  );
};

export default StreetViewPane;
