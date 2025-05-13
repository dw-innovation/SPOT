"use client";

import { getTextFeedbackWithThumbs } from "@/actions/feedback";
import { ResultOf } from "@/types/shared";

const FeedbackTable = ({
  feedback,
}: {
  feedback: ResultOf<typeof getTextFeedbackWithThumbs>;
}) => {
  if (!feedback || feedback.length === 0) {
    return <p>No data available for the selected range.</p>;
  }

  return (
    <div>
      <h2 className="text-xl font-bold">Text Feedback</h2>
      <table className="table-auto border-collapse border border-gray-200 w-full mt-4">
        <thead>
          <tr>
            <th className="border border-gray-300 px-4 py-2">#</th>
            <th className="border border-gray-300 px-4 py-2">Feedback</th>
            <th className="border border-gray-300 px-4 py-2">Date</th>
          </tr>
        </thead>
        <tbody>
          {feedback.map((item, index) => (
            <tr
              key={item.feedbackId}
              className={item.thumbs ? "bg-green-200" : "bg-red-200"}
            >
              <td className="border border-gray-300 px-4 py-2">{index + 1}</td>
              <td className="border border-gray-300 px-4 py-2">{item.text}</td>
              <td className="border border-gray-300 px-4 py-2">
                {item.date.toDateString()}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
};

export default FeedbackTable;
