"use client";

import { getTopUsers } from "@/actions/topUsers";
import Table, { Empty, td, th } from "@/components/ui/Table";
import { ResultOf } from "@/types/shared";

const TopUsersTable = ({
  topUsers,
}: {
  topUsers: ResultOf<typeof getTopUsers>;
}) => {
  if (!topUsers || topUsers.length === 0) return <Empty />;

  return (
    <Table>
      <thead>
        <tr>
          <th className={th}>#</th>
          <th className={th}>User</th>
          <th className={`${th} text-right`}>Prompts</th>
        </tr>
      </thead>
      <tbody>
        {topUsers.map((user, index) => (
          <tr key={user.username}>
            <td className={td}>{index + 1}</td>
            <td className={`${td} font-mono`}>{user.username}</td>
            <td className={`${td} text-right`}>{user.count}</td>
          </tr>
        ))}
      </tbody>
    </Table>
  );
};

export default TopUsersTable;
