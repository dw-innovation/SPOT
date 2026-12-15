import { set } from "date-fns";
import { Range } from "react-date-range";

export const formatDateRange = (dateRange: Range) => {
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

  return { startDate, endDate };
};
