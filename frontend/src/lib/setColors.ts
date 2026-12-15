import { FILL_COLORS } from "./const/colors";

/**
 * The fill colour of each result set of a new search. A set that was on the
 * map before keeps its colour; the others get the palette's colours that are
 * still free, in palette order, and the palette repeats when a search has
 * more sets than colours. Before, the new sets drew at random from the
 * colours the old sets did not use, so a follow-up search with new object
 * names ran out of colours and its sets were drawn without one.
 */
export const assignSetColors = (
  names: string[],
  previous: { name: string; fillColor?: string }[],
  palette: readonly string[] = FILL_COLORS
): string[] => {
  const kept = new Map(
    previous
      .filter((set) => set.fillColor && names.includes(set.name))
      .map((set) => [set.name, set.fillColor as string])
  );
  const used = new Set(kept.values());
  const free = palette.filter((color) => !used.has(color));
  let next = 0;
  return names.map((name) => {
    const own = kept.get(name);
    if (own) return own;
    const color =
      next < free.length ? free[next] : palette[(next - free.length) % palette.length];
    next += 1;
    return color;
  });
};

/** A set's colour for drawing, never undefined. */
export const setColor = (
  sets: { name: string; fillColor?: string }[],
  setName: string | undefined
): string =>
  sets.find((set) => set.name === setName)?.fillColor || FILL_COLORS[0];
