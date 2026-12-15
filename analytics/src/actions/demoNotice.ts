"use server";

import { connectToDatabase } from "@/lib/db";
import { demoNoticeText } from "@/lib/demo";

/** How many records of the database are demo records, and the sentence that says so ("" when none). */
export const getDemoNotice = async (): Promise<{ count: number; text: string }> => {
  let count = 0;
  for (const name of ["nlpRequests", "feedback", "errors", "requests"]) {
    const { collection } = await connectToDatabase(name);
    count += await collection.countDocuments({ demo: true });
  }
  return { count, text: demoNoticeText(count) };
};
