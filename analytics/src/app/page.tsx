"use client";

import { useState, Suspense, useEffect } from "react";
import { useDateRange } from "@/hooks/useDateRange";
import { getUsersOverTime } from "@/actions/usersOverTime";
import { getPromptsOverTime } from "@/actions/promptsOverTime";
import UsersOverTimeChart from "@/charts/UsersOverTime";
import PromptsOverTimeChart from "@/charts/PromptsOverTime";
import DateRangePickerModal from "@/components/DatePickerModal";
import TopUsersTable from "@/components/TopUsersTable";
import { set } from "date-fns";
import { type RangeKeyDict } from "react-date-range";
import { SingleResultOf } from "@/types/shared";
import { getTopUsers } from "@/actions/topUsers";

const DashboardContent = () => {
  const { dateRange, setDateRange } = useDateRange(
    "2024-12-03",
    new Date().toISOString()
  );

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
        const endDateTime =
          dateRange.endDate &&
          set(dateRange.endDate, {
            hours: 23,
            minutes: 59,
            seconds: 59,
            milliseconds: 999,
          });

        const startDate = dateRange.startDate
          ? dateRange.startDate.toISOString()
          : null;
        const endDate = endDateTime ? endDateTime.toISOString() : null;

        if (!startDate || !endDate) throw new Error("Invalid date range");

        const [usersData, promptsData, topUsersData] = await Promise.all([
          getUsersOverTime({ startDate, endDate }),
          getPromptsOverTime({ startDate, endDate }),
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
  }, [dateRange]);

  const handleDateChange = (ranges: RangeKeyDict) => {
    const { selection } = ranges;
    if (selection) {
      setDateRange({ ...dateRange, ...selection });
    }
  };

  return (
    <div>
      <div className="my-5 flex gap-2 items-center">
        <button
          className="bg-blue-500 text-white p-2 rounded"
          onClick={() => setShowDatePicker(true)}
        >
          Select Date Range
        </button>
        <div>
          Selected Range:{" "}
          <strong>
            {" "}
            {dateRange.startDate?.toLocaleDateString()} -{" "}
            {dateRange.endDate?.toLocaleDateString()}
          </strong>
        </div>
      </div>

      <DateRangePickerModal
        show={showDatePicker}
        dateRange={dateRange}
        onClose={() => setShowDatePicker(false)}
        onConfirm={(updatedRange) => {
          setDateRange(updatedRange);
          setShowDatePicker(false);
        }}
        onDateChange={handleDateChange}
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
