"use server";

import { connectToDatabase } from "@/lib/db";
import { dateMatch, normaliseErrorFields } from "@/lib/errorFields";
import { validateDateRange } from "@/lib/inputValidation";
import * as XLSX from "xlsx";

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
    ];

    const rows = documents.map((doc) =>
      header.map((key) => {
        if (key === "_id") {
          return doc[key] !== undefined ? String(doc[key]) : "";
        }
        if (key === "imr") {
          return doc[key] !== undefined
            ? JSON.stringify(doc[key], null, 2)
            : "";
        }
        return doc[key] !== undefined ? doc[key] : "";
      })
    );

    const worksheet = XLSX.utils.aoa_to_sheet([header, ...rows]);
    const workbook = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(workbook, worksheet, "Export");

    // Second sheet: errors in the same date range.
    const { collection: errors } = await connectToDatabase("errors");
    const errorDocs = await errors
      .aggregate([
        ...dateMatch(parsedStartDate, parsedEndDate),
        ...normaliseErrorFields,
        { $sort: { date: -1 } },
      ])
      .toArray();

    const errorHeader = [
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
    ];
    const errorRows = errorDocs.map((doc) =>
      errorHeader.map((key) => {
        const value = doc[key];
        if (value === undefined || value === null) return "";
        if (key === "date") return new Date(value).toISOString();
        if (key === "spotQuery") return JSON.stringify(value);
        return value;
      })
    );
    XLSX.utils.book_append_sheet(
      workbook,
      XLSX.utils.aoa_to_sheet([errorHeader, ...errorRows]),
      "Errors"
    );

    const xlsxBuffer = XLSX.write(workbook, {
      type: "array",
      bookType: "xlsx",
    });

    return new Uint8Array(xlsxBuffer);
  } catch (error) {
    console.error("Error in exportToXLSX:", error);
    throw new Error("Failed to export documents as XLSX");
  }
};
