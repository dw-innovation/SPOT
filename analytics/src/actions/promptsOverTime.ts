"use server";

import { connectToDatabase } from "@/lib/db";
import { validateDateRange } from "@/lib/inputValidation";
import {
  EXCLUDED_USERS,
  beforeRequests,
  firstRequestDate,
  mergeCounts,
  requestsMatch,
} from "@/lib/promptStores";

/** Prompts per day or month: the frontend's `requests`, and the NLP log before them (lib/promptStores). */
export const getPromptsOverTime = async ({
  startDate,
  endDate,
  timeUnit,
}: {
  startDate?: string;
  endDate?: string;
  timeUnit: "day" | "month";
}): Promise<{ date: string; count: number }[]> => {
  try {
    const { startDate: parsedStartDate, endDate: parsedEndDate } = validateDateRange({
      startDate,
      endDate,
    }).data;
    const format = timeUnit === "day" ? "%Y-%m-%d" : "%Y-%m";

    const { collection: requests } = await connectToDatabase("requests");
    const fromRequests = await requests
      .aggregate<{ date: string; count: number }>([
        ...requestsMatch(parsedStartDate, parsedEndDate),
        { $group: { _id: { $dateToString: { format, date: "$date" } }, count: { $sum: 1 } } },
        { $project: { _id: 0, date: "$_id", count: 1 } },
      ])
      .toArray();

    const { collection: nlpRequests } = await connectToDatabase("nlpRequests");
    const fromNlp = await nlpRequests
      .aggregate<{ date: string; count: number }>([
        ...(parsedStartDate && parsedEndDate
          ? [{ $match: { timestamp: { $gte: parsedStartDate, $lte: parsedEndDate } } }]
          : []),
        ...beforeRequests(await firstRequestDate(requests)),
        { $match: { timestamp: { $ne: null }, username: { $nin: EXCLUDED_USERS } } },
        {
          $addFields: {
            isoDate: { $dateFromString: { dateString: "$timestamp", format: "%Y-%m-%d %H:%M:%S" } },
          },
        },
        { $group: { _id: { $dateToString: { format, date: "$isoDate" } }, count: { $sum: 1 } } },
        { $project: { _id: 0, date: "$_id", count: 1 } },
      ])
      .toArray();

    return mergeCounts(fromRequests, fromNlp);
  } catch (error) {
    console.error("Error in getPromptsOverTime:", error);
    throw new Error("Failed to fetch aggregated data");
  }
};
