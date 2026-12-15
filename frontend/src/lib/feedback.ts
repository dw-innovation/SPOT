import { browserConsentHeaders } from "@/lib/apiServices";

/** Thumbs and a comment; the share link and the comment only reach the record with the agreement. */
export const saveFeedback = async (
  sessionLink: string | undefined,
  feedback?: boolean,
  text?: string,
  feedbackId?: string,
  reasons?: string[]
): Promise<string> => {
  const response = await fetch("/api/saveFeedback", {
    method: "POST",
    headers: { "Content-Type": "application/json", ...browserConsentHeaders() },
    body: JSON.stringify({
      data: {
        sessionLink,
        feedback,
        text,
        feedbackId,
        ...(reasons?.length ? { reasons } : {}),
      },
    }),
  });

  const result = await response.json();
  return result.id;
};
