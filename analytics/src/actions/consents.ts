"use server";

import { connectToDatabase } from "@/lib/db";
import { validateDateRange } from "@/lib/inputValidation";

/** Agreements to store what users type, given and declined, per day or month (from the `requests` records). */
export const getConsentOverTime = async ({
  startDate,
  endDate,
  timeUnit,
}: {
  startDate?: string;
  endDate?: string;
  timeUnit: "day" | "month";
}): Promise<{ date: string; given: number; declined: number }[]> => {
  try {
    const { collection } = await connectToDatabase("requests");
    const range = validateDateRange({ startDate, endDate }).data;
    const format = timeUnit === "day" ? "%Y-%m-%d" : "%Y-%m";
    const pipeline = [
      ...(range.startDate && range.endDate
        ? [{ $match: { date: { $gte: new Date(range.startDate), $lte: new Date(range.endDate) } } }]
        : []),
      { $match: { userId: { $ne: "monitor" } } },
      {
        $group: {
          _id: { $dateToString: { format, date: "$date" } },
          given: { $sum: { $cond: [{ $eq: ["$consent", true] }, 1, 0] } },
          declined: { $sum: { $cond: [{ $eq: ["$consent", true] }, 0, 1] } },
        },
      },
      { $sort: { _id: 1 } },
      { $project: { _id: 0, date: "$_id", given: 1, declined: 1 } },
    ];
    return await collection.aggregate<{ date: string; given: number; declined: number }>(pipeline).toArray();
  } catch (error) {
    console.error("Error in getConsentOverTime:", error);
    throw new Error("Failed to fetch agreements");
  }
};
