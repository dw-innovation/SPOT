"use server";

import { connectToDatabase } from "@/lib/db";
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
