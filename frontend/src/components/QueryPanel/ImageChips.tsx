import React from "react";

import { Button } from "@/components/ui/button";
import { ImageObject } from "@/lib/imageObjects";
import { cn } from "@/lib/utils";

/**
 * The objects a photo turn recognised, as chips to pick from or edit: tapping one toggles it and
 * sends a turn, like the close tag candidates do. A chip marked `in_search` is highlighted; the rest are offered
 * but not (yet) part of the search.
 */
const ImageChips = ({
  objects,
  disabled,
  onToggle,
}: {
  objects: ImageObject[];
  disabled?: boolean;
  onToggle: (name: string) => void;
}) => {
  if (objects.length === 0) return null;
  return (
    <div className="flex flex-wrap items-center gap-1 self-start text-xs" data-testid="image-chips">
      <span className="text-gray-500">Recognised in the photo:</span>
      {objects.map((o) => (
        <Button
          key={o.name}
          type="button"
          variant={o.in_search ? "default" : "outline"}
          size="sm"
          disabled={disabled}
          className={cn("h-7 px-2")}
          onClick={() => onToggle(o.name)}
          aria-pressed={o.in_search}
        >
          {o.name}
        </Button>
      ))}
    </div>
  );
};

export default ImageChips;
