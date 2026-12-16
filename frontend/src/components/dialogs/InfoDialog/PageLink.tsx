import React from "react";

import { trackAction } from "@/lib/utils";
import useGlobalStore from "@/stores/useGlobalStore";

/** A link inside an info page to another info page (a draft page of the info dialog). */
const PageLink = ({ page, label }: { page: string; label: string }) => {
  const setDialogData = useGlobalStore((state) => state.setDialogData);

  return (
    <a
      onClick={() => {
        trackAction("click", "modal", "page");
        setDialogData("info", page);
      }}
      className="inline underline text-accent-foreground hover:no-underline focus:outline-none hover:cursor-pointer"
    >
      {label}
    </a>
  );
};

export default PageLink;
