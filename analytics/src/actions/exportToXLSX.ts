"use server";

import { connectToDatabase } from "@/lib/db";
import { getDemoNotice } from "@/actions/demoNotice";
import { dateMatch, normaliseErrorFields } from "@/lib/errorFields";
import { validateDateRange } from "@/lib/inputValidation";
import { feedbackRows } from "@/lib/feedbackRows";
import { withoutMonitorErrors, withoutMonitorRequests } from "@/lib/monitorTraffic";
import { requestsMatch } from "@/lib/promptStores";
import { buildWorkbook, workbookBytes } from "@/lib/xlsxExport";

export const exportToXLSX = async ({
  startDate,
  endDate,
}: {
  startDate?: string;
  endDate?: string;
}): Promise<Uint8Array> => {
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

    const { collection: errors } = await connectToDatabase("errors");
    const errorDocs = await errors
      .aggregate([
        ...dateMatch(parsedStartDate, parsedEndDate),
        withoutMonitorErrors,
        ...normaliseErrorFields,
        { $sort: { date: -1 } },
      ])
      .toArray();

    // What users typed in the app, both paths (FE33; the text only with their agreement).
    const { collection: requests } = await connectToDatabase("requests");
    const requestDocs = await requests
      .aggregate([...requestsMatch(parsedStartDate, parsedEndDate), { $sort: { date: 1 } }])
      .toArray();

    // Thumbs and comments, each comment with the thumb it belongs to.
    const { collection: feedback } = await connectToDatabase("feedback");
    const feedbackDocs = await feedback
      .aggregate([
        ...(parsedStartDate && parsedEndDate
          ? [{ $match: { date: { $gte: new Date(parsedStartDate), $lte: new Date(parsedEndDate) } } }]
          : []),
        { $sort: { date: 1 } },
      ])
      .toArray();

    // Every cell fits (INF7): outlines and long values go to their own
    // sheets, and a sheet that fails no longer fails the whole export.
    const notice = await getDemoNotice();
    const workbook = buildWorkbook([
      ...(notice.count > 0
        ? [{ name: "Notice", header: ["notice"], rows: [{ notice: notice.text }], idColumn: "notice" }]
        : []),
      {
        name: "Requests",
        header: [
          "date",
          "path",
          "status",
          "ok",
          "errorType",
          "refusal",
          "durationMs",
          "userId",
          "consent",
          "consentVersion",
          "promptChars",
          "prompt",
          "query",
          "selfHarmRecord",
          "route",
          "requestId",
          "commit",
          "_id",
          "demo",
        ],
        rows: requestDocs ?? [],
        idColumn: "_id",
        prettyColumns: ["query"],
      },
      {
        name: "Feedback",
        header: ["date", "kind", "thumbs", "comment", "sessionLink", "id", "feedbackId", "consent", "consentVersion", "demo"],
        rows: feedbackRows(feedbackDocs ?? []),
        idColumn: "id",
      },
      {
        name: "Export",
        header: [
          "_id",
          "timestamp",
          "imr",
          "inputSentence",
          "modelVersion",
          "status",
          "username",
          "rawOutput",
          "demo",
        ],
        rows: documents ?? [],
        idColumn: "_id",
        prettyColumns: ["imr"],
      },
      {
        name: "Errors",
        header: [
          "id",
          "date",
          "errorType",
          "severity",
          "source",
          "route",
          "status",
          "message",
          "userId",
          "prompt",
          "sessionLink",
          "commit",
          "spotQuery",
          "demo",
        ],
        rows: errorDocs ?? [],
        idColumn: "id",
      },
    ]);

    return workbookBytes(workbook);
  } catch (error) {
    console.error("Error in exportToXLSX:", error);
    throw new Error("Failed to export documents as XLSX");
  }
};
