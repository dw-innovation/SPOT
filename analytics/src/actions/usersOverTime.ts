"use server";

import { connectToDatabase } from "@/lib/db";
import { SingleResultOf } from "@/types/shared";

export const getUsersOverTime = async ({
  startDate,
  endDate,
  timeUnit,
}: {
  startDate?: string;
  endDate?: string;
  timeUnit: "day" | "month";
}): Promise<{ date: string; count: number }[]> => {
  try {
    const { collection } = await connectToDatabase();

    const pipeline = [
      ...(startDate && endDate
        ? [
            {
              $match: {
                timestamp: {
                  $gte: startDate,
                  $lte: endDate,
                },
              },
            },
          ]
        : []),
      {
        $match: {
          username: { $ne: null },
        },
      },
      {
        $addFields: {
          isoDate: {
            $dateFromString: {
              dateString: "$timestamp",
              format: "%Y-%m-%d %H:%M:%S",
            },
          },
        },
      },
      {
        $group: {
          _id: {
            date: {
              $dateToString: {
                format: timeUnit === "day" ? "%Y-%m-%d" : "%Y-%m",
                date: "$isoDate",
              },
            },
            username: "$username",
          },
        },
      },
      {
        $group: {
          _id: "$_id.date",
          count: { $sum: 1 },
        },
      },
      {
        $sort: { _id: 1 },
      },
      {
        $project: {
          _id: 0,
          date: "$_id",
          count: 1,
        },
      },
    ];

    const result = await collection
      .aggregate<SingleResultOf<typeof getUsersOverTime>>(pipeline)
      .toArray();

    return result;
  } catch (error) {
    console.error("Error in getUsersPerDay:", error);
    throw new Error("Failed to fetch users per day");
  }
};
