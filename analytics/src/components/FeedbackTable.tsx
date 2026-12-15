"use client";

import { getTextFeedbackWithThumbs } from "@/actions/feedback";
import Table, { Empty, ExternalLink, td, th } from "@/components/ui/Table";
import { ResultOf } from "@/types/shared";

const FeedbackTable = ({
  feedback,
}: {
  feedback: ResultOf<typeof getTextFeedbackWithThumbs>;
}) => {
  if (!feedback || feedback.length === 0) return <Empty />;

  return (
    <Table>
      <thead>
        <tr>
          <th className={th}>Date</th>
          <th className={th}></th>
          <th className={th}>Feedback</th>
          <th className={th}>Session</th>
        </tr>
      </thead>
      <tbody>
        {feedback.map((item) => (
          <tr key={item.feedbackId}>
            <td className={`${td} whitespace-nowrap`}>
              {new Date(item.date).toLocaleDateString("en-GB")}
            </td>
            <td className={td} title={item.thumbs ? "Positive" : "Negative"}>
              {item.thumbs === null || item.thumbs === undefined
                ? "—"
                : item.thumbs
                  ? "👍"
                  : "👎"}
            </td>
            <td className={td}>
              {item.demo && <strong className="mr-1 text-amber-800">[DEMO DATA]</strong>}
              {item.text}
            </td>
            <td className={td}>
              <ExternalLink href={item.sessionLink} />
            </td>
          </tr>
        ))}
      </tbody>
    </Table>
  );
};

export default FeedbackTable;
