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
import { getRecentErrors, getTopFailingPrompts } from "@/actions/errors";
import ErrorsTable from "@/components/ErrorsTable";
import TopFailingPromptsTable from "@/components/TopFailingPromptsTable";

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
  const [recentErrors, setRecentErrors] = useState<
    SingleResultOf<typeof getRecentErrors>[] | null
  >(null);
  const [failingPrompts, setFailingPrompts] = useState<
    SingleResultOf<typeof getTopFailingPrompts>[] | null
  >(null);
  const [errorSeverity, setErrorSeverity] = useState<"all" | "error" | "info">(
    "all"
  );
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
          recentErrorsData,
          failingPromptsData,
        ] = await Promise.all([
          getUsersOverTime({ startDate, endDate, timeUnit }),
          getPromptsOverTime({ startDate, endDate, timeUnit }),
          getTopUsers({ startDate, endDate }),
          getThumbsFeedbackOverTime({ startDate, endDate, timeUnit }),
          getTextFeedbackWithThumbs({ startDate, endDate }),
          getErrorsOverTime({ startDate, endDate, timeUnit }),
          getRecentErrors({ startDate, endDate }),
          getTopFailingPrompts({ startDate, endDate }),
        ]);

        setUsersPerDay(usersData);
        setPromptsPerDay(promptsData);
        setTopUsers(topUsersData);
        setFeedbackPerDay(feedbackData);
        setFeedback(textFeedbackData);
        setErrorsPerDay(errorsData);
        setRecentErrors(recentErrorsData);
        setFailingPrompts(failingPromptsData);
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
              <div className="flex items-center gap-2">
                <h2 className="text-xl font-bold">Errors Over Time</h2>
                {(["all", "error", "info"] as const).map((s) => (
                  <button
                    key={s}
                    onClick={() => setErrorSeverity(s)}
                    className={`px-3 py-1 rounded text-sm ${
                      s === errorSeverity
                        ? "bg-blue-500 text-white"
                        : "bg-gray-200"
                    }`}
                  >
                    {s}
                  </button>
                ))}
              </div>
              {errorsPerDay ? (
                <>
                  <ErrorsOverTimeChart
                    data={errorsPerDay.filter(
                      (e) =>
                        errorSeverity === "all" || e.severity === errorSeverity
                    )}
                  />
                  <p className="mt-2 text-sm text-gray-700">
                    Dashed lines are informational outcomes (e.g. no results),
                    solid lines are failures.
                  </p>
                </>
              ) : (
                <p>No data available.</p>
              )}
            </div>
            <div className="col-span-1">
              {failingPrompts ? (
                <TopFailingPromptsTable prompts={failingPrompts} />
              ) : (
                <p>No data available.</p>
              )}
            </div>
            <div className="col-span-2">
              {recentErrors ? (
                <ErrorsTable errors={recentErrors} />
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
