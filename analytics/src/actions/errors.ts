"use server";

import { connectToDatabase } from "@/lib/db";
import { dateMatch, normaliseErrorFields } from "@/lib/errorFields";
import { validateDateRange } from "@/lib/inputValidation";
import { SingleResultOf } from "@/types/shared";

const MAX_ROWS = 500;

// Individual error documents, newest first, for the errors table.
export const getRecentErrors = async ({
  startDate,
  endDate,
}: {
  startDate?: string;
  endDate?: string;
}): Promise<
  {
    id: string;
    date: Date;
    errorType: string;
    severity: "info" | "error";
    source: "client" | "server";
    route?: string;
    message?: string;
    stack?: string;
    status?: number;
    sessionLink?: string;
    userId?: string;
    prompt?: string;
    spotQuery?: unknown;
    commit?: string;
  }[]
> => {
  try {
    const { collection } = await connectToDatabase("errors");

    const { startDate: parsedStartDate, endDate: parsedEndDate } =
      validateDateRange({ startDate, endDate }).data;

    const pipeline = [
      ...dateMatch(parsedStartDate, parsedEndDate),
      ...normaliseErrorFields,
      { $sort: { date: -1 } },
      { $limit: MAX_ROWS },
      {
        $project: {
          _id: 0,
          id: 1,
          date: 1,
          errorType: 1,
          severity: 1,
          source: 1,
          route: 1,
          message: 1,
          stack: 1,
          status: 1,
          sessionLink: 1,
          userId: 1,
          prompt: 1,
          spotQuery: 1,
          commit: 1,
          demo: 1,
        },
      },
    ];

    return collection
      .aggregate<SingleResultOf<typeof getRecentErrors>>(pipeline)
      .toArray();
  } catch (error) {
    console.error("Error in getRecentErrors:", error);
    throw new Error("Failed to fetch errors");
  }
};

// Prompts that most often end in an error, to spot query shapes the pipeline can't handle.
export const getTopFailingPrompts = async ({
  startDate,
  endDate,
}: {
  startDate?: string;
  endDate?: string;
}): Promise<
  { prompt: string; count: number; types: string[]; lastSessionLink?: string }[]
> => {
  try {
    const { collection } = await connectToDatabase("errors");

    const { startDate: parsedStartDate, endDate: parsedEndDate } =
      validateDateRange({ startDate, endDate }).data;

    const pipeline = [
      ...dateMatch(parsedStartDate, parsedEndDate),
      ...normaliseErrorFields,
      { $match: { prompt: { $exists: true, $ne: "" } } },
      { $sort: { date: -1 } },
      {
        $group: {
          _id: { $toLower: { $trim: { input: "$prompt" } } },
          prompt: { $first: "$prompt" },
          count: { $sum: 1 },
          types: { $addToSet: "$errorType" },
          lastSessionLink: { $first: "$sessionLink" },
        },
      },
      { $sort: { count: -1 } },
      { $limit: 20 },
      { $project: { _id: 0, prompt: 1, count: 1, types: 1, lastSessionLink: 1 } },
    ];

    return collection
      .aggregate<SingleResultOf<typeof getTopFailingPrompts>>(pipeline)
      .toArray();
  } catch (error) {
    console.error("Error in getTopFailingPrompts:", error);
    throw new Error("Failed to fetch top failing prompts");
  }
};
