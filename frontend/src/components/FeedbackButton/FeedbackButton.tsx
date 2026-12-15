import { useMutation } from "@tanstack/react-query";
import { CheckIcon } from "lucide-react";
import React, { useEffect, useRef, useState } from "react";

import ThumbIcon from "@/assets/icons/ThumbIcon";
import { CONSENT_TEXT } from "@/lib/consent";
import { saveFeedback } from "@/lib/feedback";
import useSaveSession from "@/lib/hooks/useSaveSession";
import { FEEDBACK_REASONS, FeedbackReason } from "@/lib/interface36";
import useConsentStore from "@/stores/useConsentStore";

import LoadingSpinner from "../LoadingSpinner";
import { Button } from "../ui/button";
import FeedbackLabel from "./FeedbackLabel";

const FeedbackButton = () => {
  const [sessionLink, setSessionLink] = useState<string>();
  const [feedbackID, setFeedbackID] = useState<string>();
  const [text, setText] = useState("");
  const [submitted, setSubmitted] = useState(false);
  const [hover, setHover] = useState(false);
  const [width, setWidth] = useState(0);
  const [height, setHeight] = useState(0);
  const [thumbsFeedback, setThumbsFeedback] = useState<boolean | undefined>();
  // After a thumbs-down, what was wrong, from a fixed list (never text; kept without the agreement too).
  const [reasons, setReasons] = useState<FeedbackReason[]>([]);
  const [reasonsSent, setReasonsSent] = useState(false);
  const reportUrl = process.env.NEXT_PUBLIC_REPORT_URL;

  const ref = useRef<HTMLDivElement>(null);
  const sessionMutation = useSaveSession({});
  // Without the agreement the thumbs are sent alone: no share link (it holds
  // the sentence and the search) and no comment.
  const agreed = useConsentStore((state) => state.agreed) === true;

  useEffect(() => {
    if (ref.current) {
      setWidth(ref.current.offsetWidth);
      setHeight(ref.current.offsetHeight);
    }
  }, []);

  const { mutate } = useMutation({
    mutationFn: async ({
      thumbs,
      textFeedback,
      reasonIds,
    }: {
      thumbs?: boolean;
      textFeedback?: string;
      reasonIds?: FeedbackReason[];
    }) => {
      thumbs !== undefined && setThumbsFeedback(thumbs);
      if (!useConsentStore.getState().agreed) {
        return saveFeedback(undefined, thumbs, undefined, feedbackID, reasonIds);
      }
      const link =
        sessionLink ??
        (await sessionMutation.mutateAsync().then((link) => {
          setSessionLink(link);
          return link;
        }));

      if (!link) throw new Error("Session link is missing");

      return saveFeedback(link, thumbs, textFeedback, feedbackID, reasonIds);
    },
    onSettled: (id) => {
      if (id) setFeedbackID(id);
    },
  });

  const handleTextSubmit = (e: React.MouseEvent<HTMLButtonElement>) => {
    e.preventDefault();
    if (!text.trim()) return;

    mutate({ textFeedback: text });
    setSubmitted(true);
  };

  const toggleReason = (id: FeedbackReason) =>
    setReasons((current) => (current.includes(id) ? current.filter((r) => r !== id) : [...current, id]));

  const sendReasons = () => {
    if (!reasons.length || reasonsSent) return;
    mutate({ reasonIds: reasons });
    setReasonsSent(true);
  };

  return (
    <div
      className="flex items-center gap-1 hover:brighter font-noto fixed right-0 top-1/2 transition-all"
      style={{
        transform: `translateX(${hover ? 0 : width}px)`,
        zIndex: 100000,
        // Centred vertically, clear of the legend and layer selector that
        // stack up from the bottom-right corner.
        marginTop: `-${height / 2}px`,
      }}
      onMouseOver={() => setHover(true)}
      onMouseOut={() => setHover(false)}
      // Opens for the keyboard too: a button inside it takes the focus.
      onFocus={() => setHover(true)}
      onBlur={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setHover(false);
      }}
    >
      <div className="grid grid-cols-[auto,1fr]">
        <div
          className="p-2 bg-orange-600 rounded-l-md flex flex-col items-center justify-center text-white"
          style={{ height: `${height}px` }}
        >
          {sessionMutation.isPending ? <LoadingSpinner /> : <FeedbackLabel />}
        </div>

        <div className="bg-white" ref={ref}>
          <div className="flex flex-col items-center gap-2 p-2">
            <span className="text-sm font-bold text-orange-600">
              Do you enjoy using SPOT?
            </span>
            <div className="flex gap-4">
              <button
                className="text-green-500 hover:text-green-700 disabled:text-gray-500"
                onClick={() => mutate({ thumbs: true })}
                disabled={!!feedbackID}
                aria-label="Yes, I enjoy using SPOT"
                title="Yes"
              >
                <ThumbIcon />
              </button>
              <button
                className="text-orange-500 hover:text-orange-700 rotate-180 disabled:text-gray-500"
                onClick={() => mutate({ thumbs: false })}
                disabled={!!feedbackID}
                aria-label="No, I do not enjoy using SPOT"
                title="No"
              >
                <ThumbIcon />
              </button>
            </div>
          </div>
        </div>

        <div
          className="bg-white transition-all col-start-2"
          style={{ transform: `translateX(${feedbackID ? 0 : width + 8}px)` }}
        >
          {thumbsFeedback === false && (
            <fieldset className="flex flex-col gap-1 p-2 text-sm" data-testid="feedback-reasons">
              <legend className="font-semibold">What was wrong?</legend>
              {FEEDBACK_REASONS.map((reason) => (
                <label key={reason.id} className="flex items-center gap-2">
                  <input
                    type="checkbox"
                    checked={reasons.includes(reason.id)}
                    disabled={reasonsSent}
                    onChange={() => toggleReason(reason.id)}
                  />
                  {reason.label}
                </label>
              ))}
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={sendReasons}
                disabled={!reasons.length || reasonsSent}
              >
                {reasonsSent && <CheckIcon className="mr-1 h-4 w-4" />}
                Send
              </Button>
            </fieldset>
          )}
          {reportUrl && (
            <p className="px-2 text-sm">
              <a href={reportUrl} target="_blank" rel="noopener noreferrer" className="underline">
                Report a problem
              </a>
            </p>
          )}
          <form className="flex flex-col p-2 gap-2">
            <textarea
              className="border rounded-sm text-sm p-2"
              value={text}
              onChange={(e) => setText(e.target.value)}
              disabled={submitted || !agreed}
              placeholder={
                !agreed
                  ? CONSENT_TEXT.feedbackNeedsConsent
                  : thumbsFeedback
                    ? "Want to share more? What did you like?"
                    : "Want to share more? What didn’t you like?"
              }
            />
            <Button
              type="button"
              variant="secondary"
              size="sm"
              onClick={handleTextSubmit}
              disabled={!agreed}
            >
              {submitted && <CheckIcon className="mr-1 h-4 w-4" />}
              Submit
            </Button>
          </form>
        </div>
      </div>
    </div>
  );
};

export default FeedbackButton;
