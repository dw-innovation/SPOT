import { describe, expect, it } from "vitest";

import {
  apiErrorFrom,
  describeError,
  errorLine,
  errorReport,
} from "@/lib/apiErrors";
import { STRINGS } from "@/lib/const/strings/errors";

describe("the error type reaches the dialog", () => {
  it("maps the query API's timeout to the timeout message", () => {
    const error = apiErrorFrom(
      504,
      {
        status: "error",
        errorType: "queryTimeout",
        message: "queryTimeout: the query ran longer than the time limit; try a smaller area",
      },
      "UnknownError"
    );
    expect(error.errorType).toBe("timeout");
    const shown = describeError(error.errorType, error.detail);
    expect(shown.title).toBe(STRINGS.timeoutTitle);
    expect(shown.description).toBe(STRINGS.timeout);
  });

  it("keeps a known key the API sends as its message", () => {
    const error = apiErrorFrom(
      422,
      { status: "error", errorType: "areaInvalid", message: "areaExceedsLimit" },
      "UnknownError"
    );
    expect(error.errorType).toBe("areaExceedsLimit");
    expect(describeError(error.errorType, error.detail).title).toBe(
      STRINGS.areaExceedsLimitTitle
    );
  });

  it("shows the reason a query did not validate", () => {
    const error = apiErrorFrom(
      400,
      {
        status: "error",
        errorType: "spot_queryInvalid",
        message: "duplicateNodeNames: two objects are named 'cafe'",
      },
      "spotQueryInvalid"
    );
    expect(error.errorType).toBe("spotQueryInvalid");
    const shown = describeError(error.errorType, error.detail);
    expect(shown.title).toBe(STRINGS.spotQueryInvalidTitle);
    expect(shown.description).toContain(STRINGS.spotQueryInvalid);
    expect(shown.description).toContain("duplicateNodeNames: two objects are named 'cafe'");
  });

  it("shows the NLP API's model fault as a model fault, keeping its type", () => {
    const error = apiErrorFrom(
      422,
      { status: "error", errorType: "imrInvalid", message: "nodes[0].name: empty" },
      "UnknownError"
    );
    expect(error.errorType).toBe("imrInvalid");
    expect(describeError(error.errorType, error.detail).title).toBe(
      STRINGS.spotQueryInvalidTitle
    );
  });

  it("never makes raw text the dialog's title", () => {
    const raw = "Expecting value: line 1 column 1 (char 0)";
    const shown = describeError(raw);
    expect(shown.title).toBe(STRINGS.unknownErrorTitle);
    expect(shown.description).toContain(raw);

    const error = apiErrorFrom(500, { status: "error", message: raw }, "UnknownError");
    expect(error.errorType).toBe("UnknownError");
    expect(describeError(error.errorType, error.detail).title).toBe(
      STRINGS.unknownErrorTitle
    );
  });

  it("reads the status when the body says nothing", () => {
    expect(apiErrorFrom(401, {}, "UnknownError").errorType).toBe("unauthenticated");
    expect(apiErrorFrom(504, null, "UnknownError").errorType).toBe("timeout");
    expect(apiErrorFrom(500, "not json", "UnknownError").errorType).toBe("UnknownError");
  });

  it("gives setError the type and the details of any error", () => {
    const error = apiErrorFrom(
      400,
      { status: "error", errorType: "valueError", message: "invalidDistance: '5 minutes'" },
      "UnknownError"
    );
    const report = errorReport(error);
    expect(report.type).toBe("valueError");
    expect(report.details.message).toBe("invalidDistance: '5 minutes'");

    const plain = errorReport(new Error("network down"));
    expect(plain.type).toBe("UnknownError");
    expect(plain.details.message).toBe("network down");
    expect(errorReport("odd").type).toBe("UnknownError");
  });

  it("does not take a database error's text for a type", () => {
    const error = apiErrorFrom(
      500,
      { status: "error", errorType: "relation \"planet\" does not exist\nLINE 1: ..." },
      "UnknownError"
    );
    expect(error.errorType).toBe("UnknownError");
    expect(describeError(error.errorType, error.detail).description).toBe(
      STRINGS.unknownError
    );
  });

  it("gives the chat panel one line with the reason", () => {
    const error = apiErrorFrom(429, { detail: "Too many messages, wait a minute." }, "UnknownError");
    expect(errorLine(error)).toBe(`${STRINGS.unknownErrorTitle}: Too many messages, wait a minute.`);
    expect(errorLine(apiErrorFrom(401, {}, "UnknownError"))).toBe(STRINGS.unauthenticatedTitle);
  });
});
