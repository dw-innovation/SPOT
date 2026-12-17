import { useState } from "react";
import { type Range } from "react-date-range";
import { exportToXLSX } from "@/actions/exportToXLSX";
import Button from "@/components/ui/Button";
import { downloadBlob } from "@/lib/download";
import { formatDateRange } from "@/lib/utils";

const DownloadXLSXButton = ({ dateRange }: { dateRange: Range }) => {
  const [busy, setBusy] = useState(false);

  const handleDownload = async () => {
    const { startDate, endDate } = formatDateRange(dateRange);
    if (!startDate || !endDate) return;

    setBusy(true);
    try {
      const data = await exportToXLSX({ startDate, endDate });
      downloadBlob(
        new Blob([data.buffer as ArrayBuffer], {
          type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        }),
        `spot_${startDate.slice(0, 10)}_to_${endDate.slice(0, 10)}.xlsx`
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <Button onClick={handleDownload} disabled={busy}>
      {busy ? "Exporting…" : "Export XLSX"}
    </Button>
  );
};

export default DownloadXLSXButton;
