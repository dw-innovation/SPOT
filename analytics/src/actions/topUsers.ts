"use server";

import { connectToDatabase } from "@/lib/db";
import { validateDateRange } from "@/lib/inputValidation";
import {
  EXCLUDED_USERS,
  beforeRequests,
  firstRequestDate,
  requestsMatch,
  topUsers,
} from "@/lib/promptStores";

/** The ten users with the most prompts: the frontend's `requests`, and the NLP log before them (lib/promptStores). */
export const getTopUsers = async ({
  startDate,
  endDate,
}: {
  startDate?: string;
  endDate?: string;
}): Promise<{ username: string; count: number }[]> => {
  try {
    const { startDate: parsedStartDate, endDate: parsedEndDate } = validateDateRange({
      startDate,
      endDate,
    }).data;

    const { collection: requests } = await connectToDatabase("requests");
    const fromRequests = await requests
      .aggregate<{ username: string; count: number }>([
        ...requestsMatch(parsedStartDate, parsedEndDate),
        { $match: { userId: { $ne: null } } },
        { $group: { _id: "$userId", count: { $sum: 1 } } },
        { $project: { _id: 0, username: "$_id", count: 1 } },
      ])
      .toArray();

    const { collection: nlpRequests } = await connectToDatabase("nlpRequests");
    const fromNlp = await nlpRequests
      .aggregate<{ username: string; count: number }>([
        ...(parsedStartDate && parsedEndDate
          ? [{ $match: { timestamp: { $gte: parsedStartDate, $lte: parsedEndDate } } }]
          : []),
        ...beforeRequests(await firstRequestDate(requests)),
        { $match: { $and: [{ username: { $ne: null } }, { username: { $nin: EXCLUDED_USERS } }] } },
        { $group: { _id: "$username", count: { $sum: 1 } } },
        { $project: { _id: 0, username: "$_id", count: 1 } },
      ])
      .toArray();

    return topUsers(10, fromRequests, fromNlp);
  } catch (error) {
    console.error("Error in getTopUsers:", error);
    throw new Error("Failed to fetch top users");
  }
};
