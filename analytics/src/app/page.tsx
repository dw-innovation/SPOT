"use client";

import { Suspense, useEffect, useState } from "react";
import { getConsentOverTime } from "@/actions/consents";
import { getDemoNotice } from "@/actions/demoNotice";
import { getErrorsOverTime } from "@/actions/errorsOverTime";
import { getRecentErrors, getTopFailingPrompts } from "@/actions/errors";
import { getTextFeedbackWithThumbs } from "@/actions/feedback";
import { getThumbsFeedbackOverTime } from "@/actions/feedbackOverTime";
import { getPromptsOverTime } from "@/actions/promptsOverTime";
import { getTopUsers } from "@/actions/topUsers";
import { getUsersOverTime } from "@/actions/usersOverTime";
import ErrorsOverTimeChart from "@/charts/ErrorsOverTime";
import FeedbackOverTimeChart from "@/charts/FeedbackOverTime";
import PromptsOverTimeChart from "@/charts/PromptsOverTime";
import UsersOverTimeChart from "@/charts/UsersOverTime";
import DateRangePickerModal from "@/components/DatePickerModal";
import DownloadData from "@/components/DownloadData";
import DownloadXLSXButton from "@/components/DownloadXLSXButton";
import ErrorsTable, { useErrorFilters } from "@/components/ErrorsTable";
import ConsentTable from "@/components/ConsentTable";
import FeedbackTable from "@/components/FeedbackTable";
import TopFailingPromptsTable from "@/components/TopFailingPromptsTable";
import TopUsersTable from "@/components/TopUsersTable";
import Button from "@/components/ui/Button";
import Card from "@/components/ui/Card";
import SegmentedControl from "@/components/ui/SegmentedControl";
import { useDateRange } from "@/hooks/useDateRange";
import { formatDateRange } from "@/lib/utils";
import { ResultOf } from "@/types/shared";

type TimeUnit = "day" | "month";
type Severity = "all" | "error" | "info";

const TIME_UNITS = ["day", "month"] as const;
const SEVERITIES = ["all", "error", "info"] as const;

type DashboardData = {
  users: ResultOf<typeof getUsersOverTime>;
  prompts: ResultOf<typeof getPromptsOverTime>;
  topUsers: ResultOf<typeof getTopUsers>;
  feedbackOverTime: ResultOf<typeof getThumbsFeedbackOverTime>;
  feedback: ResultOf<typeof getTextFeedbackWithThumbs>;
  errorsOverTime: ResultOf<typeof getErrorsOverTime>;
  errors: ResultOf<typeof getRecentErrors>;
  failingPrompts: ResultOf<typeof getTopFailingPrompts>;
  consents: ResultOf<typeof getConsentOverTime>;
};

const sum = (rows: { count: number }[]) =>
  rows.reduce((total, row) => total + row.count, 0);

const useDashboardData = (
  startDate: string | null,
  endDate: string | null,
  timeUnit: TimeUnit
) => {
  const [data, setData] = useState<DashboardData | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!startDate || !endDate) return;
    let cancelled = false;

    const load = async () => {
      setLoading(true);
      setError(null);
      try {
        const range = { startDate, endDate };
        const [
          users,
          prompts,
          topUsers,
          feedbackOverTime,
          feedback,
          errorsOverTime,
          errors,
          failingPrompts,
          consents,
        ] = await Promise.all([
          getUsersOverTime({ ...range, timeUnit }),
          getPromptsOverTime({ ...range, timeUnit }),
          getTopUsers(range),
          getThumbsFeedbackOverTime({ ...range, timeUnit }),
          getTextFeedbackWithThumbs(range),
          getErrorsOverTime({ ...range, timeUnit }),
          getRecentErrors(range),
          getTopFailingPrompts(range),
          getConsentOverTime({ ...range, timeUnit }),
        ]);
        if (cancelled) return;
        setData({
          users,
          prompts,
          topUsers,
          feedbackOverTime,
          feedback,
          errorsOverTime,
          errors,
          failingPrompts,
          consents,
        });
      } catch (e) {
        if (!cancelled) setError(e instanceof Error ? e.message : "Failed to load");
      } finally {
        if (!cancelled) setLoading(false);
      }
    };

    load();
    return () => {
      cancelled = true;
    };
  }, [startDate, endDate, timeUnit]);

  return { data, loading, error };
};

const useDemoNotice = () => {
  const [text, setText] = useState("");
  useEffect(() => {
    getDemoNotice()
      .then((notice) => setText(notice.text))
      .catch(() => setText(""));
  }, []);
  return text;
};

const DashboardContent = () => {
  const demoNotice = useDemoNotice();
  const { dateRange, setDateRange } = useDateRange();
  const [timeUnit, setTimeUnit] = useState<TimeUnit>("day");
  const [errorSeverity, setErrorSeverity] = useState<Severity>("all");
  const [showDatePicker, setShowDatePicker] = useState(false);

  const { startDate, endDate } = formatDateRange(dateRange);
  const { data, loading, error } = useDashboardData(startDate, endDate, timeUnit);
  const { rows: errorRows, controls: errorControls } = useErrorFilters(
    data?.errors ?? []
  );

  const filteredErrorsOverTime = (data?.errorsOverTime ?? []).filter(
    (e) => errorSeverity === "all" || e.severity === errorSeverity
  );

  return (
    <div className="flex flex-col gap-6">
      {demoNotice && (
        <div
          role="note"
          className="rounded-lg border border-amber-400 bg-amber-50 px-4 py-2 text-sm font-semibold text-amber-900"
        >
          {demoNotice}
        </div>
      )}
      <header className="sticky top-0 z-10 -mx-2 flex flex-wrap items-center gap-3 border-b border-gray-200 bg-white/95 px-2 py-3 backdrop-blur">
        <h1 className="text-xl font-bold">SPOT Dashboard</h1>
        {process.env.NEXT_PUBLIC_STATUS_URL && (
          <nav aria-label="SPOT status and analytics" className="flex gap-1 text-sm">
            <a className="rounded border border-gray-300 px-3 py-1 text-blue-700" href={process.env.NEXT_PUBLIC_STATUS_URL}>
              Status
            </a>
            <span aria-current="page" className="rounded border border-gray-300 bg-gray-100 px-3 py-1 font-semibold">
              Analytics
            </span>
          </nav>
        )}
        <Button variant="secondary" onClick={() => setShowDatePicker(true)}>
          {dateRange.startDate?.toLocaleDateString("en-GB")} –{" "}
          {dateRange.endDate?.toLocaleDateString("en-GB")}
        </Button>
        <SegmentedControl
          options={TIME_UNITS}
          value={timeUnit}
          onChange={setTimeUnit}
        />
        {loading && (
          <span className="text-sm text-gray-500" aria-live="polite">
            Loading…
          </span>
        )}
        {error && <span className="text-sm text-red-600">{error}</span>}
        <div className="ml-auto">
          <DownloadXLSXButton dateRange={dateRange} />
        </div>
      </header>

      {showDatePicker && (
        <DateRangePickerModal
          dateRange={dateRange}
          onClose={() => setShowDatePicker(false)}
          onConfirm={(range) => {
            setDateRange(range);
            setShowDatePicker(false);
          }}
        />
      )}

      <div
        className={`grid grid-cols-1 gap-6 transition-opacity lg:grid-cols-2 ${
          loading ? "opacity-60" : ""
        }`}
      >
        <Card
          title="Users Over Time"
          actions={
            data && (
              <>
                <span className="text-sm text-gray-500">
                  Total: <strong>{sum(data.users)}</strong>
                </span>
                <DownloadData data={data.users} filename="users.csv" />
              </>
            )
          }
        >
          {data && <UsersOverTimeChart data={data.users} />}
        </Card>

        <Card
          title="Prompts Over Time"
          actions={
            data && (
              <>
                <span className="text-sm text-gray-500">
                  Total: <strong>{sum(data.prompts)}</strong>
                </span>
                <DownloadData data={data.prompts} filename="prompts.csv" />
              </>
            )
          }
        >
          {data && <PromptsOverTimeChart data={data.prompts} />}
        </Card>

        <Card title="Top 10 Users" className="lg:col-span-2">
          {data && <TopUsersTable topUsers={data.topUsers} />}
        </Card>

        <Card title="Feedback Over Time">
          {data && <FeedbackOverTimeChart data={data.feedbackOverTime} />}
        </Card>

        <Card
          title="Text Feedback"
          actions={
            data && (
              <DownloadData
                data={data.feedback.map((item) => ({
                  date: new Date(item.date).toISOString(),
                  thumbs: item.thumbs === null || item.thumbs === undefined ? "" : item.thumbs ? "up" : "down",
                  comment: item.text,
                  session: item.sessionLink,
                  demo: item.demo ? "DEMO DATA" : "",
                }))}
                filename="comments.csv"
              />
            )
          }
        >
          {data && <FeedbackTable feedback={data.feedback} />}
        </Card>

        <Card title="Agreements to store what users type">
          {data && <ConsentTable rows={data.consents} />}
        </Card>

        <Card
          title="Errors Over Time"
          actions={
            <SegmentedControl
              options={SEVERITIES}
              value={errorSeverity}
              onChange={setErrorSeverity}
            />
          }
        >
          {data && (
            <>
              <ErrorsOverTimeChart data={filteredErrorsOverTime} />
              <p className="text-xs text-gray-500">
                Dashed lines are informational outcomes (e.g. no results); solid
                lines are failures.
              </p>
            </>
          )}
        </Card>

        <Card title="Top Failing Prompts">
          {data && <TopFailingPromptsTable prompts={data.failingPrompts} />}
        </Card>

        <Card id="errors" title="Errors" className="lg:col-span-2" actions={errorControls}>
          {data && <ErrorsTable errors={errorRows} />}
        </Card>
      </div>
    </div>
  );
};

export default function Dashboard() {
  return (
    <Suspense fallback={<p className="p-4">Loading…</p>}>
      <DashboardContent />
    </Suspense>
  );
}
