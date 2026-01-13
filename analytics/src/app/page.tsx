"use client";

import { useState, Suspense, useEffect } from "react";
import { useDateRange } from "@/hooks/useDateRange";
import { getUsersOverTime } from "@/actions/usersOverTime";
import { getPromptsOverTime } from "@/actions/promptsOverTime";
import UsersOverTimeChart from "@/charts/UsersOverTime";
import PromptsOverTimeChart from "@/charts/PromptsOverTime";
import ErrorsOverTimeChart from "@/charts/ErrorsOverTime";
import FeedbackOverTimeChart from "@/charts/FeedbackOverTime";
import DateRangePickerModal from "@/components/DatePickerModal";
import TopUsersTable from "@/components/TopUsersTable";
import { SingleResultOf } from "@/types/shared";
import { getTopUsers } from "@/actions/topUsers";
import { formatDateRange } from "@/lib/utils";
import DownloadButton from "@/components/DownloadXLSXButton";
import { getThumbsFeedbackOverTime } from "@/actions/feedbackOverTime";
import { getTextFeedbackWithThumbs } from "@/actions/feedback";
import FeedbackTable from "@/components/FeedbackTable";
import { getErrorsOverTime } from "@/actions/errorsOverTime";
import DownloadData from "@/components/DownloadData";

const DashboardContent = () => {
  // Set default to last month
  const endDate = new Date();
  const startDate = new Date();
  startDate.setMonth(startDate.getMonth() - 1);

  const { dateRange, setDateRange } = useDateRange(
    startDate.toISOString(),
    endDate.toISOString()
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
  const [feedbackPerDay, setFeedbackPerDay] = useState<
    SingleResultOf<typeof getThumbsFeedbackOverTime>[] | null
  >(null);
  const [feedback, setFeedback] = useState<
    SingleResultOf<typeof getTextFeedbackWithThumbs>[] | null
  >(null);

  const [errorsPerDay, setErrorsPerDay] = useState<
    SingleResultOf<typeof getErrorsOverTime>[] | null
  >(null);
  const [showDatePicker, setShowDatePicker] = useState(false);
  const [isLoading, setIsLoading] = useState(false);

  useEffect(() => {
    const fetchData = async () => {
      setIsLoading(true);
      try {
        const { startDate, endDate } = formatDateRange(dateRange);

        if (!startDate || !endDate) throw new Error("Invalid date range");

        const [
          usersData,
          promptsData,
          topUsersData,
          feedbackData,
          textFeedbackData,
          errorsData,
        ] = await Promise.all([
          getUsersOverTime({ startDate, endDate, timeUnit }),
          getPromptsOverTime({ startDate, endDate, timeUnit }),
          getTopUsers({ startDate, endDate }),
          getThumbsFeedbackOverTime({ startDate, endDate, timeUnit }),
          getTextFeedbackWithThumbs({ startDate, endDate }),
          getErrorsOverTime({ startDate, endDate, timeUnit }),
        ]);

        setUsersPerDay(usersData);
        setPromptsPerDay(promptsData);
        setTopUsers(topUsersData);
        setFeedbackPerDay(feedbackData);
        setFeedback(textFeedbackData);
        setErrorsPerDay(errorsData);
      } catch (error) {
        console.error("Error fetching data:", error);
      } finally {
        setIsLoading(false);
      }
    };
    fetchData();
  }, [dateRange, timeUnit]);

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
            {dateRange.startDate?.toLocaleDateString("en-GB")} -{" "}
            {dateRange.endDate?.toLocaleDateString("en-GB")}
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
        <DownloadButton dateRange={dateRange} />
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
                <>
                  <UsersOverTimeChart data={usersPerDay} />
                  <p className="mt-2 text-sm text-gray-700">
                    Total Users:{" "}
                    <strong>
                      {usersPerDay.reduce((sum, item) => sum + item.count, 0)}
                    </strong>
                  </p>
                  <DownloadData data={usersPerDay} />
                </>
              ) : (
                <p>No data available.</p>
              )}
            </div>
            <div>
              <h2 className="text-xl font-bold">Prompts Over Time</h2>
              {promptsPerDay ? (
                <>
                  <PromptsOverTimeChart data={promptsPerDay} />
                  <p className="mt-2 text-sm text-gray-700">
                    Total Prompts:{" "}
                    <strong>
                      {promptsPerDay.reduce((sum, item) => sum + item.count, 0)}
                    </strong>
                  </p>
                  <DownloadData data={promptsPerDay} />
                </>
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
            <div className="col-span-1">
              <h2 className="text-xl font-bold">Feedback Over Time</h2>
              {feedbackPerDay ? (
                <FeedbackOverTimeChart data={feedbackPerDay} />
              ) : (
                <p>No data available.</p>
              )}
            </div>
            <div className="col-span-1">
              {feedback ? (
                <FeedbackTable feedback={feedback} />
              ) : (
                <p>No data available.</p>
              )}
            </div>
            <div className="col-span-1">
              <h2 className="text-xl font-bold">Errors Over Time</h2>
              {errorsPerDay ? (
                <ErrorsOverTimeChart data={errorsPerDay} />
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
