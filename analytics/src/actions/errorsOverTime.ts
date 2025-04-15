"use server";

import { connectToDatabase } from "@/lib/db";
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
}): Promise<{ date: string; count: number; type: string }[]> => {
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
      ...(parsedStartDate && parsedEndDate
        ? [
            {
              $match: {
                date: {
                  $gte: new Date(parsedStartDate),
                  $lte: new Date(parsedEndDate),
                },
              },
            },
          ]
        : []),
      {
        $addFields: {
          errorType: {
            $ifNull: ["$error.params.errorType", "Unknown error occurred"],
          },
        },
      },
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
          count: 1,
        },
      },
    ];

    console.log(JSON.stringify(pipeline, null, 2));

    const result = await collection
      .aggregate<SingleResultOf<typeof getErrorsOverTime>>(pipeline)
      .toArray();

    return result;
  } catch (error) {
    console.error("Error in getErrorsOverTime:", error);
    throw new Error("Failed to fetch errors per day");
  }
};
