"use server";

import { connectToDatabase } from "@/lib/db";
import { validateDateRange } from "@/lib/inputValidation";
import { SingleResultOf } from "@/types/shared";

export const getTopUsers = async ({
  startDate,
  endDate,
}: {
  startDate?: string;
  endDate?: string;
}): Promise<{ username: string; count: number }[]> => {
  try {
    const { collection } = await connectToDatabase("nlpRequests");

    const parsedInput = validateDateRange({
      startDate,
      endDate,
    });

    const { startDate: parsedStartDate, endDate: parsedEndDate } =
      parsedInput.data;

    const pipeline = [
      ...(startDate && endDate
        ? [
            {
              $match: {
                timestamp: {
                  $gte: parsedStartDate,
                  $lte: parsedEndDate,
                },
              },
            },
          ]
        : []),
      {
        $match: {
          $and: [
            { username: { $ne: null } },
            { username: { $ne: "KID2-736b0" } },
          ],
        },
      },
      {
        $group: {
          _id: "$username",
          count: { $sum: 1 },
        },
      },
      {
        $sort: { count: -1 },
      },
      {
        $limit: 10,
      },
      {
        $project: {
          _id: 0,
          username: "$_id",
          count: 1,
        },
      },
    ];

    const result = await collection
      .aggregate<SingleResultOf<typeof getTopUsers>>(pipeline)
      .toArray();

    return result;
  } catch (error) {
    console.error("Error in getTopUsers:", error);
    throw new Error("Failed to fetch top users");
  }
};
