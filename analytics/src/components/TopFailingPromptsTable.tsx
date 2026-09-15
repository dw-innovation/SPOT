"use client";

import { getTopFailingPrompts } from "@/actions/errors";
import { ResultOf } from "@/types/shared";

const cell = "border border-gray-300 px-3 py-2 align-top";

const TopFailingPromptsTable = ({
  prompts,
}: {
  prompts: ResultOf<typeof getTopFailingPrompts>;
}) => {
  if (!prompts || prompts.length === 0) {
    return <p>No data available for the selected range.</p>;
  }

  return (
    <div>
      <h2 className="text-xl font-bold">Top Failing Prompts</h2>
      <table className="table-auto border-collapse border border-gray-200 w-full mt-4 text-sm">
        <thead>
          <tr>
            <th className={cell}>#</th>
            <th className={cell}>Prompt</th>
            <th className={cell}>Errors</th>
            <th className={cell}>Types</th>
            <th className={cell}>Session</th>
          </tr>
        </thead>
        <tbody>
          {prompts.map((row, index) => (
            <tr key={row.prompt}>
              <td className={cell}>{index + 1}</td>
              <td className={cell}>{row.prompt}</td>
              <td className={cell}>{row.count}</td>
              <td className={`${cell} font-mono`}>{row.types.join(", ")}</td>
              <td className={cell}>
                {row.lastSessionLink ? (
                  <a
                    href={row.lastSessionLink}
                    target="_blank"
                    rel="noreferrer"
                    className="text-blue-600 underline"
                  >
                    open
                  </a>
                ) : (
                  "—"
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
};

export default TopFailingPromptsTable;
