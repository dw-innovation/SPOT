// Drift check for the IMR schema (imr.v2). The query API owns the schema
// (apis/osmquery/app/schemas/imr.v2.json); the frontend keeps a
// byte-identical copy in schemas/imr.v2.json. The check fails when
//   - the copy differs from the query API's file, read from IMR_SCHEMA_SOURCE or
//     from a checkout next to this one (skipped when neither exists, unless --strict), or
//   - the literal types in src/types/spotQuery.ts (operators, node, edge and area
//     types) differ from the schema's.
// Run: pnpm check:imr-schema [--strict]
import { existsSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const copyPath = join(root, "schemas", "imr.v2.json");
const sourcePath =
  process.env.IMR_SCHEMA_SOURCE ||
  resolve(root, "..", "apis", "osmquery", "app", "schemas", "imr.v2.json");
const strict = process.argv.includes("--strict");
const problems = [];

const copy = readFileSync(copyPath);
if (existsSync(sourcePath)) {
  if (!copy.equals(readFileSync(sourcePath))) {
    problems.push(`${copyPath} differs from ${sourcePath}: copy the query API's file`);
  }
} else if (strict) {
  problems.push(`the query API's schema is not at ${sourcePath} (set IMR_SCHEMA_SOURCE)`);
} else {
  console.log(`skipped the comparison: no query API schema at ${sourcePath}`);
}

const schema = JSON.parse(copy.toString("utf8"));
const defs = schema.definitions;
const expected = {
  operator: defs.Condition.properties.operator.enum,
  node: [defs.Cluster.properties.type.const, defs.NWR.properties.type.const],
  edge: [
    defs.ContainsEdge.properties.type.const,
    defs.DistanceEdge.properties.type.const,
    defs.IntersectsEdge.properties.type.const,
  ],
  area: defs.Area.properties.type.enum,
};
const types = readFileSync(join(root, "src", "types", "spotQuery.ts"), "utf8");
const literals = (pattern) =>
  [...types.matchAll(pattern)].flatMap((m) => [...m[1].matchAll(/"([^"]+)"/g)].map((l) => l[1]));
const found = {
  operator: literals(/operator:\s*((?:"[^"]+"\s*\|?\s*)+);/g),
  node: literals(/type:\s*("(?:cluster|nwr)")/g),
  edge: literals(/type:\s*("(?:contains|distance|intersects)")/g),
  area: literals(/type:\s*("(?:area|bbox|circle|along|areas)")/g),
};
for (const [what, values] of Object.entries(expected)) {
  const a = [...new Set(values)].sort().join(" ");
  const b = [...new Set(found[what])].sort().join(" ");
  if (a !== b) {
    problems.push(`${what} types: schema has [${a}], src/types/spotQuery.ts has [${b}]`);
  }
}

if (problems.length) {
  for (const problem of problems) console.error(problem);
  process.exit(1);
}
console.log(`imr.v2 schema copy ok (${schema.$id})`);
