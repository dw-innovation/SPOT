import { exportToXLSX } from "@/actions/exportToXLSX";
import { formatDateRange } from "@/lib/utils";
import React from "react";
import { type Range } from "react-date-range";

const DownloadButton = ({ dateRange }: { dateRange: Range }) => {
  const handleDownload = async () => {
    const { startDate, endDate } = formatDateRange(dateRange);
    if (!startDate || !endDate) throw new Error("Invalid date range");

    const data = await exportToXLSX({ startDate, endDate });
    const blob = new Blob([data.buffer as ArrayBuffer], {
      type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    });
    const url = window.URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `prompts_${startDate}_to_${endDate}.xlsx`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    window.URL.revokeObjectURL(url);
  };

  return (
    <button
      className="px-4 py-2 rounded bg-blue-500 text-white ml-auto"
      onClick={handleDownload}
    >
      download prompts
    </button>
  );
};

export default DownloadButton;
