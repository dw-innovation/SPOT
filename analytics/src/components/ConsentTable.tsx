"use client";

import { getConsentOverTime } from "@/actions/consents";
import Table, { Empty, td, th } from "@/components/ui/Table";
import { ResultOf } from "@/types/shared";

const ConsentTable = ({ rows }: { rows: ResultOf<typeof getConsentOverTime> }) => {
  if (!rows || rows.length === 0) return <Empty />;
  const given = rows.reduce((total, row) => total + row.given, 0);
  const declined = rows.reduce((total, row) => total + row.declined, 0);
  return (
    <div className="flex flex-col gap-2">
      <p className="text-sm text-gray-500">
        Given: <strong>{given}</strong>, declined: <strong>{declined}</strong>
      </p>
      <Table>
        <thead>
          <tr>
            <th className={th}>Period</th>
            <th className={th}>Given</th>
            <th className={th}>Declined</th>
          </tr>
        </thead>
        <tbody>
          {rows.slice(-14).map((row) => (
            <tr key={row.date}>
              <td className={td}>{row.date}</td>
              <td className={td}>{row.given}</td>
              <td className={td}>{row.declined}</td>
            </tr>
          ))}
        </tbody>
      </Table>
    </div>
  );
};

export default ConsentTable;
