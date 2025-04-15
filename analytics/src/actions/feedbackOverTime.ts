"use server";

import { connectToDatabase } from "@/lib/db";
import { validateDateRangeTimeUnit } from "@/lib/inputValidation";
import { SingleResultOf } from "@/types/shared";

export const getThumbsFeedbackOverTime = async ({
  startDate,
  endDate,
  timeUnit,
}: {
  startDate?: string;
  endDate?: string;
  timeUnit: "day" | "month";
}): Promise<{ date: string; thumbsUp: number; thumbsDown: number }[]> => {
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

    const { collection } = await connectToDatabase("feedback");

    const dateFormat = parsedTimeUnit === "day" ? "%Y-%m-%d" : "%Y-%m";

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
          feedbackValue: {
            $cond: {
              if: { $eq: [{ $type: "$feedback.data.feedback" }, "bool"] },
              then: "$feedback.data.feedback",
              else: null,
            },
          },
        },
      },
      {
        $match: {
          feedbackValue: { $in: [true, false] },
        },
      },
      {
        $group: {
          _id: {
            $dateTrunc: {
              date: "$date",
              unit: parsedTimeUnit,
            },
          },
          thumbsUp: {
            $sum: {
              $cond: [{ $eq: ["$feedbackValue", true] }, 1, 0],
            },
          },
          thumbsDown: {
            $sum: {
              $cond: [{ $eq: ["$feedbackValue", false] }, 1, 0],
            },
          },
        },
      },
      {
        $sort: { _id: 1 },
      },
      {
        $project: {
          _id: 0,
          date: {
            $dateToString: {
              format: dateFormat,
              date: "$_id",
            },
          },
          thumbsUp: 1,
          thumbsDown: 1,
        },
      },
    ];

    const result = await collection
      .aggregate<SingleResultOf<typeof getThumbsFeedbackOverTime>>(pipeline)
      .toArray();

    return result;
  } catch (error) {
    console.error("Error in getThumbsFeedbackOverTime:", error);
    throw new Error("Failed to fetch thumbs feedback over time");
  }
};
