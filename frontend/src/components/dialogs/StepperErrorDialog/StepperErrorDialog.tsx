import { SymbolIcon } from "@radix-ui/react-icons";
import React from "react";
import ReactMarkdown from "react-markdown";

import { Button } from "@/components/ui/button";
import { describeError } from "@/lib/apiErrors";
import useStrings from "@/lib/contexts/useStrings";
import useGlobalStore from "@/stores/useGlobalStore";

import Dialog from "../Dialog";

const DIALOG_NAME = "stepperError";

const StepperErrorDialog = () => {
  const { errorDialogTitle, errorDialogStartOverButton } = useStrings();
  const toggleDialog = useGlobalStore((state) => state.toggleDialog);
  const errorType = useGlobalStore((state) => state.errorType);
  const errorDetail = useGlobalStore((state) => state.errorDetail);
  const clearError = useGlobalStore((state) => state.clearError);
  const resetSteps = useGlobalStore((state) => state.resetSteps);
  const setSearchActive = useGlobalStore((state) => state.setSearchActive);

  const handleStartOverClick = () => {
    resetSteps();
    setSearchActive(false);
    toggleDialog(DIALOG_NAME);

    setTimeout(() => {
      clearError();
    }, 300);
  };

  return (
    <Dialog dialogName={DIALOG_NAME} dialogTitle={errorDialogTitle()}>
      <ReactMarkdown>{describeError(errorType, errorDetail).description}</ReactMarkdown>
      <Button onClick={handleStartOverClick}>
        <SymbolIcon />
        {errorDialogStartOverButton()}
      </Button>
    </Dialog>
  );
};

export default StepperErrorDialog;
