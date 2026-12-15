type Env = Record<string, string | undefined>;

// The NLP API's one model key since it removed the T5, Llama and SageMaker
// paths. The old default "t5" is answered with a 400 `unknownModel` there.
export const DEFAULT_NLP_MODEL = "llmhub";

/** The model key the one-shot path sends to the NLP API (`NLP_MODEL`). */
export const nlpModel = (env: Env = process.env): string =>
  env.NLP_MODEL?.trim() || DEFAULT_NLP_MODEL;
