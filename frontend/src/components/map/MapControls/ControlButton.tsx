import { type Map } from "leaflet";
import React, { useRef } from "react";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import useDisableMapInteraction from "@/stores/useDisableMapInteraction";

type Props = {
  onClick: () => Map | false;
  children: React.ReactNode;
  className?: string;
  /** What the icon does, for screen readers and as a tooltip. */
  label: string;
};

const ControlButton = ({ onClick, children, className, label }: Props) => {
  const buttonRef = useRef<HTMLButtonElement>(null);
  useDisableMapInteraction(buttonRef);

  return (
    <div>
      <Button
        onClick={onClick}
        size={"fit"}
        ref={buttonRef}
        aria-label={label}
        title={label}
        className={cn(
          "flex items-center justify-center w-5 leading-none shadow-lg aspect-square",
          className
        )}
      >
        {children}
      </Button>
    </div>
  );
};

export default ControlButton;
