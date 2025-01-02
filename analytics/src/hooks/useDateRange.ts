import { useState, useEffect } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { Range } from "react-date-range";
import { format, parseISO } from "date-fns";

export const useDateRange = (defaultStart: string, defaultEnd: string) => {
  const router = useRouter();
  const searchParams = useSearchParams();

  const [dateRange, setDateRange] = useState<Range>({
    startDate: new Date(defaultStart),
    endDate: new Date(defaultEnd),
    key: "selection",
  });

  useEffect(() => {
    const startDateParam = searchParams.get("startDate");
    const endDateParam = searchParams.get("endDate");

    if (startDateParam && endDateParam) {
      const startDate = parseISO(startDateParam);
      const endDate = parseISO(endDateParam);

      if (!isNaN(startDate.getTime()) && !isNaN(endDate.getTime())) {
        setDateRange({ startDate, endDate, key: "selection" });
      }
    }
  }, [searchParams]);

  useEffect(() => {
    const { startDate, endDate } = dateRange;
    const searchParams = new URLSearchParams(window.location.search);

    if (startDate && endDate) {
      searchParams.set("startDate", format(startDate, "yyyy-MM-dd"));
      searchParams.set("endDate", format(endDate, "yyyy-MM-dd"));

      const newUrl = `${window.location.pathname}?${searchParams.toString()}`;
      router.replace(newUrl);
    }
  }, [dateRange, router]);

  return { dateRange, setDateRange };
};
