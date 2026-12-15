import { useSession } from "next-auth/react";
import React, { useEffect } from "react";

import { Button } from "@/components/ui/button";
import { CONSENT_TEXT } from "@/lib/consent";
import useConsentStore from "@/stores/useConsentStore";

/** Reads the user's answer once they are signed in, and stores one given before. */
export const useConsentAnswer = () => {
  const { status } = useSession();
  const agreed = useConsentStore((state) => state.agreed);
  const consentStatus = useConsentStore((state) => state.status);
  const load = useConsentStore((state) => state.load);

  useEffect(() => {
    if (status === "authenticated") load();
  }, [status, load]);

  return { agreed, ready: consentStatus === "ready" || status !== "authenticated" };
};

/**
 * Before the first message: the question whether what the
 * user types may be stored (the logging decision of 27 Nov 2026). Agree and
 * decline are equally easy; no message is sent before an answer.
 */
const ConsentGate = () => {
  const answer = useConsentStore((state) => state.answer);
  const error = useConsentStore((state) => state.error);
  const wordingChanged = useConsentStore((state) => state.wordingChanged);

  return (
    <section
      aria-labelledby="consent-question"
      className="flex flex-col gap-2 p-3 text-sm border rounded-md border-gray-300 bg-gray-50"
    >
      <h4 id="consent-question" className="font-semibold">
        {CONSENT_TEXT.question}
      </h4>
      {wordingChanged && <p className="text-gray-700 font-medium">{CONSENT_TEXT.wordingChanged}</p>}
      <p className="text-gray-700">{CONSENT_TEXT.explanation}</p>
      <div className="flex flex-col gap-2 sm:flex-row">
        {/* The same style for both: neither answer is the easier one. */}
        <Button type="button" variant="outline" className="flex-1" onClick={() => answer(true)}>
          {CONSENT_TEXT.agree}
        </Button>
        <Button type="button" variant="outline" className="flex-1" onClick={() => answer(false)}>
          {CONSENT_TEXT.decline}
        </Button>
      </div>
      <p className="text-xs italic text-gray-500">{CONSENT_TEXT.placeholderNote}</p>
      {error && (
        <p role="alert" className="text-xs text-red-600">
          {error}
        </p>
      )}
    </section>
  );
};

export default ConsentGate;
