import React from "react";

import { foundLine, truncationLine } from "@/lib/results";
import useResultsStore from "@/stores/useResultsStore";

// What the last search found, and a warning when the query API cut a set at
// its limit: without it, a cut set looked complete.
const ResultsNote = () => {
  const summary = useResultsStore((state) => state.summary);
  if (!summary || summary.total === 0) return null;

  const found = foundLine(summary);
  const truncated = truncationLine(summary);

  return (
    <div className="flex flex-col gap-1" role="status">
      {found && <p className="px-2 text-sm text-gray-600">{found}</p>}
      {truncated && (
        <p className="px-2 py-1.5 text-sm text-amber-800 border border-amber-200 rounded-md bg-amber-50">
          {truncated}
        </p>
      )}
    </div>
  );
};

export default ResultsNote;
