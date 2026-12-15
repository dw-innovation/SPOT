// Shared aggregation stages for the `errors` collection.
// Older documents only carry `error.params.errorType`; newer ones are flat
// and add severity/source/message/etc. These stages normalise both shapes.
export const normaliseErrorFields = [
  {
    $addFields: {
      errorType: {
        $ifNull: ["$errorType", "$error.params.errorType", "Unknown error occurred"],
      },
      sessionLink: { $ifNull: ["$sessionLink", "$error.params.sessionLink"] },
    },
  },
  {
    $addFields: {
      severity: {
        $ifNull: [
          "$severity",
          { $cond: [{ $eq: ["$errorType", "noResults"] }, "info", "error"] },
        ],
      },
      source: { $ifNull: ["$source", "client"] },
    },
  },
];

export const dateMatch = (startDate?: string, endDate?: string) =>
  startDate && endDate
    ? [
        {
          $match: {
            date: { $gte: new Date(startDate), $lte: new Date(endDate) },
          },
        },
      ]
    : [];
