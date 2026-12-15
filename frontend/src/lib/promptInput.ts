/**
 * Whether the Search button is off. Only an empty input or a search that is
 * still running turn it off: the same sentence can be sent again, for
 * a fresh answer after a failure or a changed map. Before, the button stayed
 * off while the input equalled the last sentence.
 */
export const searchDisabled = (input: string, searchActive: boolean): boolean =>
  searchActive || input.trim() === "";

/** The cache key of a sentence's transformation (NaturalLanguageTransformationStep). */
export const transformQueryKey = (sentence: string) => [
  "transformNLToSpotQuery",
  sentence,
];
