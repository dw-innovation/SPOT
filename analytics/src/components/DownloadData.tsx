import React from "react";

type Props = {
  data: {
    date: string;
    count: number;
  }[];
};

const DownloadData = ({ data }: Props) => {
  const handleDownload = () => {
    if (!data || data.length === 0) return;
    const header = Object.keys(data[0]);
    const csvRows = [
      header.join(","),
      ...data.map((row) =>
        header
          .map((field) => JSON.stringify(row[field as keyof typeof row] ?? ""))
          .join(",")
      ),
    ];
    const csvContent = csvRows.join("\n");
    const blob = new Blob([csvContent], { type: "text/csv" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "data.csv";
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  };

  return (
    <button
      className="px-4 py-2 rounded bg-blue-500 text-white ml-auto"
      onClick={handleDownload}
    >
      Download CSV
    </button>
  );
};

export default DownloadData;
