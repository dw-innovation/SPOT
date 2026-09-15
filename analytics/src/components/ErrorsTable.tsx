"use client";

import { Fragment, useMemo, useState } from "react";
import { getRecentErrors } from "@/actions/errors";
import SegmentedControl from "@/components/ui/SegmentedControl";
import Table, { Empty, ExternalLink, td, th } from "@/components/ui/Table";
import { ResultOf, SingleResultOf } from "@/types/shared";

type ErrorRow = SingleResultOf<typeof getRecentErrors>;
type Severity = "all" | "error" | "info";

const SEVERITIES = ["error", "info", "all"] as const;

const Pre = ({ children }: { children: string }) => (
  <pre className="max-h-64 overflow-auto rounded bg-gray-50 p-2 text-xs">
    {children}
  </pre>
);

const DetailRow = ({ error }: { error: ErrorRow }) => (
  <tr>
    <td colSpan={7} className="border-b border-gray-100 bg-gray-50/60 px-3 py-3">
      <dl className="grid grid-cols-[7rem,1fr] gap-x-4 gap-y-2 text-sm">
        <dt className="font-semibold">Message</dt>
        <dd className="whitespace-pre-wrap break-words">
          {error.message ?? "—"}
        </dd>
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
              <Pre>{JSON.stringify(error.spotQuery, null, 2)}</Pre>
            </dd>
          </>
        )}
        {error.stack && (
          <>
            <dt className="font-semibold">Stack</dt>
            <dd>
              <Pre>{error.stack}</Pre>
            </dd>
          </>
        )}
      </dl>
    </td>
  </tr>
);

// Filter controls live outside the table so the parent Card can put them in its header.
export const useErrorFilters = (errors: ErrorRow[]) => {
  const [severity, setSeverity] = useState<Severity>("error");
  const [type, setType] = useState("all");

  const types = useMemo(
    () => [...new Set(errors.map((e) => e.errorType))].sort(),
    [errors]
  );

  const rows = useMemo(
    () =>
      errors.filter(
        (e) =>
          (severity === "all" || e.severity === severity) &&
          (type === "all" || e.errorType === type)
      ),
    [errors, severity, type]
  );

  const controls = (
    <>
      <SegmentedControl
        options={SEVERITIES}
        value={severity}
        onChange={setSeverity}
      />
      <select
        className="rounded-md border border-gray-300 px-2 py-1 text-sm"
        value={type}
        onChange={(e) => setType(e.target.value)}
      >
        <option value="all">All types</option>
        {types.map((t) => (
          <option key={t} value={t}>
            {t}
          </option>
        ))}
      </select>
      <span className="text-sm text-gray-500">{rows.length} rows</span>
    </>
  );

  return { rows, controls };
};

const ErrorsTable = ({ errors }: { errors: ResultOf<typeof getRecentErrors> }) => {
  const [expanded, setExpanded] = useState<string | null>(null);

  if (errors.length === 0) {
    return <Empty>No errors for the selected range and filters.</Empty>;
  }

  return (
    <Table>
      <thead>
        <tr>
          <th className={th}>Date</th>
          <th className={th}>Type</th>
          <th className={th}>Source</th>
          <th className={th}>Route</th>
          <th className={th}>User</th>
          <th className={th}>Session</th>
          <th className={th}></th>
        </tr>
      </thead>
      <tbody>
        {errors.map((error) => (
          <Fragment key={error.id}>
            <tr>
              <td className={`${td} whitespace-nowrap`}>
                {new Date(error.date).toLocaleString("en-GB")}
              </td>
              <td className={td}>
                <span
                  className={`rounded px-1.5 py-0.5 font-mono text-xs ${
                    error.severity === "info"
                      ? "bg-yellow-100 text-yellow-800"
                      : "bg-red-100 text-red-800"
                  }`}
                >
                  {error.errorType}
                </span>
              </td>
              <td className={td}>{error.source}</td>
              <td className={`${td} font-mono text-xs`}>{error.route ?? "—"}</td>
              <td className={`${td} font-mono text-xs`}>{error.userId ?? "—"}</td>
              <td className={td}>
                <ExternalLink href={error.sessionLink} />
              </td>
              <td className={td}>
                <button
                  type="button"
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
    </Table>
  );
};

export default ErrorsTable;
