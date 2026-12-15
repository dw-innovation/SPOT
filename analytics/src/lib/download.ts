// Trigger a browser download for an in-memory blob.
export const downloadBlob = (blob: Blob, filename: string) => {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
};

export const toCSV = (rows: Record<string, unknown>[]): string => {
  if (rows.length === 0) return "";
  const header = Object.keys(rows[0]);
  return [
    header.join(","),
    ...rows.map((row) =>
      header.map((field) => JSON.stringify(row[field] ?? "")).join(",")
    ),
  ].join("\n");
};
