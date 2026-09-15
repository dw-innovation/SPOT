import { useCallback, useMemo } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { Range } from "react-date-range";
import { format, isValid, parseISO, startOfDay, subMonths } from "date-fns";

const DATE_FORMAT = "yyyy-MM-dd";

const parseParam = (value: string | null): Date | null => {
  if (!value) return null;
  const date = parseISO(value);
  return isValid(date) ? date : null;
};

// The URL is the single source of truth for the selected range, so that
// reloading / sharing a link keeps the selection and state never has to be
// synced back and forth (which previously triggered a second fetch on mount).
export const useDateRange = () => {
  const router = useRouter();
  const searchParams = useSearchParams();

  const startParam = searchParams.get("startDate");
  const endParam = searchParams.get("endDate");

  const dateRange = useMemo<Range>(() => {
    const today = startOfDay(new Date());
    return {
      startDate: parseParam(startParam) ?? subMonths(today, 1),
      endDate: parseParam(endParam) ?? today,
      key: "selection",
    };
  }, [startParam, endParam]);

  const setDateRange = useCallback(
    (range: Range) => {
      if (!range.startDate || !range.endDate) return;
      const params = new URLSearchParams(searchParams.toString());
      params.set("startDate", format(range.startDate, DATE_FORMAT));
      params.set("endDate", format(range.endDate, DATE_FORMAT));
      router.replace(`?${params.toString()}`);
    },
    [router, searchParams]
  );

  return { dateRange, setDateRange };
};
