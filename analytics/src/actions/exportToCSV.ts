"use server";

import { connectToDatabase } from "@/lib/db";
import { validateDateRange } from "@/lib/inputValidation";
import { withoutMonitorRequests } from "@/lib/monitorTraffic";
import { stringify } from "csv-stringify/sync";

export const exportToCSV = async ({
  startDate,
  endDate,
}: {
  startDate?: string;
  endDate?: string;
}): Promise<string> => {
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
      withoutMonitorRequests,
    ];

    const documents = await collection.aggregate(pipeline).toArray();

    const header = [
      "_id",
      "timestamp",
      "imr",
      "inputSentence",
      "modelVersion",
      "status",
      "username",
      "rawOutput",
      "demo",
    ];
    const rows = documents.map((doc) =>
      header.map((key) => (doc[key] !== undefined ? doc[key] : ""))
    );

    const csvData = stringify([header, ...rows]);

    return csvData;
  } catch (error) {
    console.error("Error in exportToCSV:", error);
    throw new Error("Failed to export documents as CSV");
  }
};
