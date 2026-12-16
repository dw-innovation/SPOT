"use server";

import { connectToDatabase } from "@/lib/db";
import { validateDateRangeTimeUnit } from "@/lib/inputValidation";
import {
  EXCLUDED_USERS,
  beforeRequests,
  countUsersPerDate,
  firstRequestDate,
  requestsMatch,
} from "@/lib/promptStores";

/** Different users per day or month: the frontend's `requests`, and the NLP log before them (lib/promptStores). */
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
    const {
      startDate: parsedStartDate,
      endDate: parsedEndDate,
      timeUnit: parsedTimeUnit,
    } = validateDateRangeTimeUnit({ startDate, endDate, timeUnit }).data;
    const format = parsedTimeUnit === "day" ? "%Y-%m-%d" : "%Y-%m";

    const { collection: requests } = await connectToDatabase("requests");
    const fromRequests = await requests
      .aggregate<{ date: string; user: string }>([
        ...requestsMatch(parsedStartDate, parsedEndDate),
        { $match: { userId: { $ne: null } } },
        { $group: { _id: { date: { $dateToString: { format, date: "$date" } }, user: "$userId" } } },
        { $project: { _id: 0, date: "$_id.date", user: "$_id.user" } },
      ])
      .toArray();

    const { collection: nlpRequests } = await connectToDatabase("nlpRequests");
    const fromNlp = await nlpRequests
      .aggregate<{ date: string; user: string }>([
        ...(parsedStartDate && parsedEndDate
          ? [{ $match: { timestamp: { $gte: parsedStartDate, $lte: parsedEndDate } } }]
          : []),
        ...beforeRequests(await firstRequestDate(requests)),
        { $match: { $and: [{ username: { $ne: null } }, { username: { $nin: EXCLUDED_USERS } }] } },
        {
          $addFields: {
            isoDate: { $dateFromString: { dateString: "$timestamp", format: "%Y-%m-%d %H:%M:%S" } },
          },
        },
        { $group: { _id: { date: { $dateToString: { format, date: "$isoDate" } }, user: "$username" } } },
        { $project: { _id: 0, date: "$_id.date", user: "$_id.user" } },
      ])
      .toArray();

    return countUsersPerDate(fromRequests, fromNlp);
  } catch (error) {
    console.error("Error in getUsersOverTime:", error);
    throw new Error("Failed to fetch users per day");
  }
};
