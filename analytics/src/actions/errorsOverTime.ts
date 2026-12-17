"use server";

import { connectToDatabase } from "@/lib/db";
import { dateMatch, normaliseErrorFields } from "@/lib/errorFields";
import { validateDateRangeTimeUnit } from "@/lib/inputValidation";
import { SingleResultOf } from "@/types/shared";

export const getErrorsOverTime = async ({
  startDate,
  endDate,
  timeUnit,
}: {
  startDate?: string;
  endDate?: string;
  timeUnit: "day" | "month";
}): Promise<
  { date: string; count: number; type: string; severity: "info" | "error" }[]
> => {
  try {
    const parsedInput = validateDateRangeTimeUnit({
      startDate,
      endDate,
      timeUnit,
    });

    const {
      startDate: parsedStartDate,
      endDate: parsedEndDate,
      timeUnit: parsedTimeUnit,
    } = parsedInput.data;

    const { collection } = await connectToDatabase("errors");

    const pipeline = [
      ...dateMatch(parsedStartDate, parsedEndDate),
      ...normaliseErrorFields,
      {
        $group: {
          _id: {
            date: {
              $dateToString: {
                format: parsedTimeUnit === "day" ? "%Y-%m-%d" : "%Y-%m",
                date: "$date",
              },
            },
            type: "$errorType",
            severity: "$severity",
          },
          count: { $sum: 1 },
        },
      },
      {
        $sort: { "_id.date": 1 },
      },
      {
        $project: {
          _id: 0,
          date: "$_id.date",
          type: "$_id.type",
          severity: "$_id.severity",
          count: 1,
        },
      },
    ];

    const result = await collection
      .aggregate<SingleResultOf<typeof getErrorsOverTime>>(pipeline)
      .toArray();

    return result;
  } catch (error) {
    console.error("Error in getErrorsOverTime:", error);
    throw new Error("Failed to fetch errors per day");
  }
};
