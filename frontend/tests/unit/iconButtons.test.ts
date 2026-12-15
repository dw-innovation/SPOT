import { readdirSync, readFileSync, statSync } from "node:fs";
import path from "node:path";

import { describe, expect, it } from "vitest";

const SRC = path.join(__dirname, "..", "..", "src");

const tsxFiles = (dir: string): string[] =>
  readdirSync(dir).flatMap((name) => {
    const full = path.join(dir, name);
    if (statSync(full).isDirectory()) return name === "ui" ? [] : tsxFiles(full);
    return full.endsWith(".tsx") ? [full] : [];
  });

// A button whose only content is an icon element (<SomethingIcon ... />) and
// whose opening tag has no aria-label: a screen reader announces it as
// "button" and nothing else.
const unlabelledIconButtons = (source: string): string[] => {
  const found: string[] = [];
  const pattern = /<(button|Button)\b([^>]*)>([\s\S]*?)<\/\1>/g;
  for (const match of source.matchAll(pattern)) {
    const [, , attributes, content] = match;
    const onlyIcon = /^\s*<\w*Icon\b[^>]*\/>\s*$/.test(content);
    if (onlyIcon && !/aria-label/.test(attributes)) found.push(match[0].slice(0, 80));
  }
  return found;
};

describe("icon buttons have labels", () => {
  it("finds an unlabelled icon button (the check works)", () => {
    expect(unlabelledIconButtons("<button onClick={x}>\n  <TrashIcon />\n</button>")).toHaveLength(1);
    expect(unlabelledIconButtons('<button aria-label="Remove"><TrashIcon /></button>')).toHaveLength(0);
  });

  it("has none in the app's components", () => {
    const offenders = tsxFiles(SRC).flatMap((file) =>
      unlabelledIconButtons(readFileSync(file, "utf8")).map(
        (button) => `${path.relative(SRC, file)}: ${button}`
      )
    );
    expect(offenders).toEqual([]);
  });
});
