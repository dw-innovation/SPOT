"use client";

import { getTopFailingPrompts } from "@/actions/errors";
import Table, { Empty, ExternalLink, td, th } from "@/components/ui/Table";
import { ResultOf } from "@/types/shared";

const TopFailingPromptsTable = ({
  prompts,
}: {
  prompts: ResultOf<typeof getTopFailingPrompts>;
}) => {
  if (!prompts || prompts.length === 0) return <Empty />;

  return (
    <Table>
      <thead>
        <tr>
          <th className={th}>#</th>
          <th className={th}>Prompt</th>
          <th className={`${th} text-right`}>Errors</th>
          <th className={th}>Types</th>
          <th className={th}>Session</th>
        </tr>
      </thead>
      <tbody>
        {prompts.map((row, index) => (
          <tr key={row.prompt}>
            <td className={td}>{index + 1}</td>
            <td className={td}>{row.prompt}</td>
            <td className={`${td} text-right`}>{row.count}</td>
            <td className={`${td} font-mono text-xs`}>{row.types.join(", ")}</td>
            <td className={td}>
              <ExternalLink href={row.lastSessionLink} />
            </td>
          </tr>
        ))}
      </tbody>
    </Table>
  );
};

export default TopFailingPromptsTable;
