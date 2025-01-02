"use server";

import { connectToDatabase } from "@/lib/db";
import { stringify } from "csv-stringify/sync";

export const exportToCSV = async ({
  startDate,
  endDate,
}: {
  startDate?: string;
  endDate?: string;
}): Promise<string> => {
  try {
    const { collection } = await connectToDatabase();

    const documents = await collection.find({}).toArray();

    const header = Object.keys(documents[0] || {});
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
