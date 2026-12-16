"use server";

import { connectToDatabase } from "@/lib/db";
import { validateDateRange } from "@/lib/inputValidation";
import { SingleResultOf } from "@/types/shared";

export const getTextFeedbackWithThumbs = async ({
  startDate,
  endDate,
}: {
  startDate?: string;
  endDate?: string;
}): Promise<
  {
    sessionLink: string;
    text: string;
    feedbackId: string;
    thumbs: boolean | null;
    date: Date;
    demo?: boolean;
  }[]
> => {
  try {
    const { collection } = await connectToDatabase("feedback");

    const parsedInput = validateDateRange({
      startDate,
      endDate,
    });

    const { startDate: parsedStartDate, endDate: parsedEndDate } =
      parsedInput.data;

    const pipeline = [
      ...(parsedStartDate && parsedEndDate
        ? [
            {
              $match: {
                date: {
                  $gte: new Date(parsedStartDate),
                  $lte: new Date(parsedEndDate),
                },
              },
            },
          ]
        : []),
      {
        $match: {
          "feedback.data.text": { $exists: true, $ne: "" },
          "feedback.data.feedbackId": { $exists: true },
        },
      },
      {
        $lookup: {
          from: "feedback",
          let: { targetId: "$feedback.data.feedbackId" },
          pipeline: [
            {
              $match: {
                $expr: {
                  $and: [
                    { $eq: [{ $type: "$feedback.data.feedback" }, "bool"] },
                    { $eq: ["$id", "$$targetId"] },
                  ],
                },
              },
            },
            {
              $project: {
                _id: 0,
                feedbackThumb: "$feedback.data.feedback",
              },
            },
          ],
          as: "thumbMatch",
        },
      },
      {
        $addFields: {
          thumbs: { $arrayElemAt: ["$thumbMatch.feedbackThumb", 0] },
        },
      },
      {
        $project: {
          _id: 0,
          sessionLink: "$feedback.data.sessionLink",
          text: "$feedback.data.text",
          feedbackId: "$feedback.data.feedbackId",
          thumbs: 1,
          date: 1,
          demo: 1,
        },
      },
      {
        $sort: {
          date: -1,
        },
      },
    ];

    const result = await collection
      .aggregate<SingleResultOf<typeof getTextFeedbackWithThumbs>>(pipeline)
      .toArray();

    return result;
  } catch (error) {
    console.error("Error in getTextFeedbackWithThumbs:", error);
    throw new Error("Failed to fetch text feedback with thumbs");
  }
};
