// The Feedback sheet of the XLSX export. The frontend stores a thumb as `feedback.data.feedback` (true = up)
// with its own `id`, and a comment as `feedback.data.text` with `feedback.data.feedbackId`, the id of the thumb
// it belongs to. One row per record; a comment also shows its thumb when that thumb is among the records.

type FeedbackDoc = {
  id?: string;
  date?: Date | string;
  consent?: boolean;
  consentVersion?: string;
  demo?: boolean;
  feedback?: { data?: { feedback?: unknown; text?: unknown; feedbackId?: unknown; sessionLink?: unknown } };
};

const thumb = (value: unknown): string => (value === true ? "up" : value === false ? "down" : "");

export const feedbackRows = (docs: FeedbackDoc[]): Record<string, unknown>[] => {
  const thumbs = new Map<string, unknown>();
  for (const doc of docs) {
    const data = doc.feedback?.data;
    if (doc.id && typeof data?.feedback === "boolean") thumbs.set(doc.id, data.feedback);
  }
  return docs.map((doc) => {
    const data = doc.feedback?.data ?? {};
    const isComment = typeof data.text === "string";
    const feedbackId = typeof data.feedbackId === "string" ? data.feedbackId : "";
    return {
      date: doc.date instanceof Date ? doc.date.toISOString() : (doc.date ?? ""),
      kind: isComment ? "comment" : typeof data.feedback === "boolean" ? "thumbs" : "other",
      thumbs: isComment ? thumb(thumbs.get(feedbackId)) : thumb(data.feedback),
      comment: isComment ? data.text : "",
      sessionLink: typeof data.sessionLink === "string" ? data.sessionLink : "",
      id: doc.id ?? "",
      feedbackId,
      consent: doc.consent,
      consentVersion: doc.consentVersion,
      demo: doc.demo,
    };
  });
};
