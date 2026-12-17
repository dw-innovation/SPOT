import { ReactNode } from "react";

export const th = "border-b border-gray-200 px-3 py-2 text-left font-semibold";
export const td = "border-b border-gray-100 px-3 py-2 align-top";

export const Empty = ({ children }: { children?: ReactNode }) => (
  <p className="text-sm text-gray-500">
    {children ?? "No data available for the selected range."}
  </p>
);

export const ExternalLink = ({ href }: { href?: string }) =>
  href ? (
    <a
      href={href}
      target="_blank"
      rel="noreferrer"
      className="text-blue-600 underline"
    >
      open
    </a>
  ) : (
    <span className="text-gray-400">—</span>
  );

const Table = ({ children }: { children: ReactNode }) => (
  <div className="overflow-x-auto">
    <table className="w-full border-collapse text-sm">{children}</table>
  </div>
);

export default Table;
