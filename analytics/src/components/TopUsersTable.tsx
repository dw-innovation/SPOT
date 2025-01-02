"use client";

import { getTopUsers } from "@/actions/topUsers";
import { ResultOf } from "@/types/shared";

const TopUsersTable = ({
  topUsers,
}: {
  topUsers: ResultOf<typeof getTopUsers>;
}) => {
  if (!topUsers || topUsers.length === 0) {
    return <p>No data available for the selected range.</p>;
  }

  return (
    <div>
      <h2 className="text-xl font-bold">Top 10 Users</h2>
      <table className="table-auto border-collapse border border-gray-200 w-full mt-4">
        <thead>
          <tr>
            <th className="border border-gray-300 px-4 py-2">Rank</th>
            <th className="border border-gray-300 px-4 py-2">User Name</th>
            <th className="border border-gray-300 px-4 py-2">Prompts</th>
          </tr>
        </thead>
        <tbody>
          {topUsers.map((user, index) => (
            <tr key={user.username}>
              <td className="border border-gray-300 px-4 py-2">{index + 1}</td>
              <td className="border border-gray-300 px-4 py-2">
                {user.username}
              </td>
              <td className="border border-gray-300 px-4 py-2">{user.count}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
};

export default TopUsersTable;
