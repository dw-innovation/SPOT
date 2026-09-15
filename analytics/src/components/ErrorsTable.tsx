"use client";

import { Fragment, useMemo, useState } from "react";
import { getRecentErrors } from "@/actions/errors";
import { ResultOf, SingleResultOf } from "@/types/shared";

type ErrorRow = SingleResultOf<typeof getRecentErrors>;

const cell = "border border-gray-300 px-3 py-2 align-top";

const DetailRow = ({ error }: { error: ErrorRow }) => (
  <tr>
    <td colSpan={7} className="border border-gray-300 bg-gray-50 px-3 py-2">
      <dl className="grid grid-cols-[8rem,1fr] gap-x-4 gap-y-1 text-sm">
        <dt className="font-semibold">Message</dt>
        <dd className="whitespace-pre-wrap break-words">{error.message ?? "—"}</dd>
        {error.status !== undefined && (
          <>
            <dt className="font-semibold">HTTP status</dt>
            <dd>{error.status}</dd>
          </>
        )}
        {error.commit && (
          <>
            <dt className="font-semibold">Commit</dt>
            <dd className="font-mono">{error.commit}</dd>
          </>
        )}
        {error.prompt && (
          <>
            <dt className="font-semibold">Prompt</dt>
            <dd className="whitespace-pre-wrap break-words">{error.prompt}</dd>
          </>
        )}
        {error.spotQuery !== undefined && error.spotQuery !== null && (
          <>
            <dt className="font-semibold">Spot query</dt>
            <dd>
              <pre className="max-h-64 overflow-auto rounded bg-white p-2 text-xs">
                {JSON.stringify(error.spotQuery, null, 2)}
              </pre>
            </dd>
          </>
        )}
        {error.stack && (
          <>
            <dt className="font-semibold">Stack</dt>
            <dd>
              <pre className="max-h-64 overflow-auto rounded bg-white p-2 text-xs">
                {error.stack}
              </pre>
            </dd>
          </>
        )}
      </dl>
    </td>
  </tr>
);

const ErrorsTable = ({ errors }: { errors: ResultOf<typeof getRecentErrors> }) => {
  const [severity, setSeverity] = useState<"all" | "error" | "info">("error");
  const [typeFilter, setTypeFilter] = useState<string>("all");
  const [expanded, setExpanded] = useState<string | null>(null);

  const types = useMemo(
    () => [...new Set(errors.map((e) => e.errorType))].sort(),
    [errors]
  );

  const rows = errors.filter(
    (e) =>
      (severity === "all" || e.severity === severity) &&
      (typeFilter === "all" || e.errorType === typeFilter)
  );

  return (
    <div>
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-xl font-bold">Errors</h2>
        {(["error", "info", "all"] as const).map((s) => (
          <button
            key={s}
            onClick={() => setSeverity(s)}
            className={`px-3 py-1 rounded text-sm ${
              s === severity ? "bg-blue-500 text-white" : "bg-gray-200"
            }`}
          >
            {s}
          </button>
        ))}
        <select
          className="ml-auto rounded border border-gray-300 px-2 py-1 text-sm"
          value={typeFilter}
          onChange={(e) => setTypeFilter(e.target.value)}
        >
          <option value="all">All types</option>
          {types.map((t) => (
            <option key={t} value={t}>
              {t}
            </option>
          ))}
        </select>
        <span className="text-sm text-gray-600">{rows.length} rows</span>
      </div>

      {rows.length === 0 ? (
        <p className="mt-4">No errors for the selected range and filters.</p>
      ) : (
        <table className="table-auto border-collapse border border-gray-200 w-full mt-4 text-sm">
          <thead>
            <tr>
              <th className={cell}>Date</th>
              <th className={cell}>Type</th>
              <th className={cell}>Source</th>
              <th className={cell}>Route</th>
              <th className={cell}>User</th>
              <th className={cell}>Session</th>
              <th className={cell}></th>
            </tr>
          </thead>
          <tbody>
            {rows.map((error) => (
              <Fragment key={error.id}>
                <tr
                  className={error.severity === "info" ? "bg-yellow-50" : "bg-red-50"}
                >
                  <td className={`${cell} whitespace-nowrap`}>
                    {new Date(error.date).toLocaleString("en-GB")}
                  </td>
                  <td className={`${cell} font-mono`}>{error.errorType}</td>
                  <td className={cell}>{error.source}</td>
                  <td className={`${cell} font-mono`}>{error.route ?? "—"}</td>
                  <td className={`${cell} font-mono`}>{error.userId ?? "—"}</td>
                  <td className={cell}>
                    {error.sessionLink ? (
                      <a
                        href={error.sessionLink}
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
                  <td className={cell}>
                    <button
                      className="text-blue-600 underline"
                      onClick={() =>
                        setExpanded(expanded === error.id ? null : error.id)
                      }
                    >
                      {expanded === error.id ? "hide" : "details"}
                    </button>
                  </td>
                </tr>
                {expanded === error.id && <DetailRow error={error} />}
              </Fragment>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
};

export default ErrorsTable;
