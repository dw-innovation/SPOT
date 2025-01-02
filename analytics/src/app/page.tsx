"use client";

import { useState, Suspense, useEffect } from "react";
import { useDateRange } from "@/hooks/useDateRange";
import { getUsersOverTime } from "@/actions/usersOverTime";
import { getPromptsOverTime } from "@/actions/promptsOverTime";
import UsersOverTimeChart from "@/charts/UsersOverTime";
import PromptsOverTimeChart from "@/charts/PromptsOverTime";
import DateRangePickerModal from "@/components/DatePickerModal";
import TopUsersTable from "@/components/TopUsersTable";
import { SingleResultOf } from "@/types/shared";
import { getTopUsers } from "@/actions/topUsers";
import { exportToCSV } from "@/actions/exportToCSV";
import { formatDateRange } from "@/lib/utils";

const DashboardContent = () => {
  const { dateRange, setDateRange } = useDateRange(
    "2024-12-03",
    new Date().toISOString()
  );
  const [timeUnit, setTimeUnit] = useState<"day" | "month">("day");

  const [usersPerDay, setUsersPerDay] = useState<
    SingleResultOf<typeof getUsersOverTime>[] | null
  >(null);
  const [promptsPerDay, setPromptsPerDay] = useState<
    SingleResultOf<typeof getPromptsOverTime>[] | null
  >(null);
  const [topUsers, setTopUsers] = useState<
    SingleResultOf<typeof getTopUsers>[] | null
  >(null);
  const [showDatePicker, setShowDatePicker] = useState(false);
  const [isLoading, setIsLoading] = useState(false);

  useEffect(() => {
    const fetchData = async () => {
      setIsLoading(true);
      try {
        const { startDate, endDate } = formatDateRange(dateRange);

        if (!startDate || !endDate) throw new Error("Invalid date range");

        const [usersData, promptsData, topUsersData] = await Promise.all([
          getUsersOverTime({ startDate, endDate, timeUnit }),
          getPromptsOverTime({ startDate, endDate, timeUnit }),
          getTopUsers({ startDate, endDate }),
        ]);

        setUsersPerDay(usersData);
        setPromptsPerDay(promptsData);
        setTopUsers(topUsersData);
      } catch (error) {
        console.error("Error fetching data:", error);
      } finally {
        setIsLoading(false);
      }
    };
    fetchData();
  }, [dateRange, timeUnit]);

  const handleDownload = async () => {
    const { startDate, endDate } = formatDateRange(dateRange);
    if (!startDate || !endDate) throw new Error("Invalid date range");

    const data = await exportToCSV({ startDate, endDate });
    const blob = new Blob([data], { type: "text/csv" });
    const url = window.URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `prompts_${startDate}_to_${endDate}.csv`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    window.URL.revokeObjectURL(url);
  };

  return (
    <div>
      <div className="my-5 flex gap-2 items-center w-full">
        <button
          className="bg-blue-500 text-white p-2 rounded"
          onClick={() => setShowDatePicker(true)}
        >
          Select Date Range
        </button>
        <div>
          Selected Range:{" "}
          <strong>
            {dateRange.startDate?.toLocaleDateString()} -{" "}
            {dateRange.endDate?.toLocaleDateString()}
          </strong>
        </div>
        {(["day", "month"] as Array<"day" | "month">).map((unit) => (
          <button
            onClick={() => setTimeUnit(unit)}
            key={unit}
            className={`px-4 py-2 rounded ${
              unit === timeUnit ? "bg-blue-500 text-white" : "bg-gray-200"
            }`}
          >
            {unit}
          </button>
        ))}
        <button
          className="px-4 py-2 rounded  bg-blue-500 text-white justify-self-end"
          onClick={handleDownload}
        >
          download prompts
        </button>
      </div>

      <DateRangePickerModal
        show={showDatePicker}
        dateRange={dateRange}
        onClose={() => setShowDatePicker(false)}
        onConfirm={(dateRange) => {
          setDateRange(dateRange);
          setShowDatePicker(false);
        }}
      />

      <div className="grid grid-cols-2 gap-6 mt-10">
        {isLoading ? (
          <p className="text-center">Loading data...</p>
        ) : (
          <>
            <div>
              <h2 className="text-xl font-bold">Users Over Time</h2>
              {usersPerDay ? (
                <UsersOverTimeChart data={usersPerDay} />
              ) : (
                <p>No data available.</p>
              )}
            </div>
            <div>
              <h2 className="text-xl font-bold">Prompts Over Time</h2>
              {promptsPerDay ? (
                <PromptsOverTimeChart data={promptsPerDay} />
              ) : (
                <p>No data available.</p>
              )}
            </div>
            <div className="col-span-2">
              <h2 className="text-xl font-bold">Prompts Over Time</h2>
              {topUsers ? (
                <TopUsersTable topUsers={topUsers} />
              ) : (
                <p>No data available.</p>
              )}
            </div>
          </>
        )}
      </div>
    </div>
  );
};

export default function Dashboard() {
  return (
    <Suspense fallback={<p>Loading...</p>}>
      <DashboardContent />
    </Suspense>
  );
}
