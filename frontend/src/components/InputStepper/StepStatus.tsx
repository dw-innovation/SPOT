import { XIcon } from "lucide-react";
import React from "react";

import LoadingSpinner from "@/components/LoadingSpinner";

/**
 * Progress row for a search step running inline in the query panel.
 *
 * The steps used to fill a dialog, where a large spinner and a carousel of
 * reassuring sentences had room. Inline next to the conversation they need to
 * be one quiet line. With `onStop`, an X at the end stops the step (the user's
 * demo test, 30 Nov 2026: a search started by mistake could not be stopped).
 */
const StepStatus = ({ label, onStop }: { label: string; onStop?: () => void }) => (
  <div
    role="status"
    className="flex items-center gap-2 px-2 py-1.5 text-sm text-gray-600 border rounded-md bg-gray-50"
  >
    <LoadingSpinner size="1rem" />
    <span className="flex-1">{label}</span>
    {onStop && (
      <button
        type="button"
        onClick={onStop}
        aria-label="Stop the search"
        title="Stop the search"
        className="p-0.5 -mr-0.5 rounded-sm text-gray-500 hover:text-gray-900 hover:bg-gray-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        <XIcon className="w-4 h-4" />
      </button>
    )}
  </div>
);

export default StepStatus;
