import { areaPhrase } from "@/lib/areaResolve";
import { ChatProperty, ChatQuery } from "@/types/chatQuery";
import { Edge, Node, SpotQuery } from "@/types/spotQuery";

/**
 * The summary box as plain data, so a test (the conversation suite of the benchmark, through the Node bridge)
 * can read what the user sees without rendering the page. SearchSummary.tsx shows the same words; a unit test
 * renders the component and compares its text with `text` here.
 */
export type SummaryOf = {
  /** One label per pill, in the order shown: the entity's display name and its details. */
  pills: string[];
  /** The area phrase: "in Bonn", "in the current map view", "within 2 km of ...". */
  place: string;
  /** The whole sentence, as the box reads. Empty when there is no search. */
  text: string;
};

export const propertyLabel = ({ name, operator, value }: ChatProperty) => {
  if (!value) return name;
  if (operator === "<" || operator === ">") return `${name} ${operator} ${value}`;
  return `${name} ${value}`;
};

/** "at least 2", "at most 3", "2 to 5": the count of a distance edge (SearchSummary.tsx shows the same). */
export const countText = (edge: Edge) =>
  edge.min_count !== undefined && edge.max_count === undefined
    ? `at least ${edge.min_count}`
    : edge.min_count === undefined
      ? `at most ${edge.max_count}`
      : `${edge.min_count} to ${edge.max_count}`;

const withDetails = (name: string, details: string[]) => (details.length ? `${name} ${details.join(", ")}` : name);

export const summaryOf = ({
  spotQuery,
  chatQuery,
}: {
  spotQuery: Pick<SpotQuery, "nodes" | "edges" | "area">;
  chatQuery?: ChatQuery | null;
}): SummaryOf => {
  const { nodes, edges, area } = spotQuery;
  if (nodes.length === 0) return { pills: [], place: "", text: "" };

  const pills: string[] = [];
  const pill = (id: number): string => {
    const node = nodes.find((n: Node) => n.id === id);
    if (!node) return "";
    const entity = chatQuery?.entities.find((e) => e.id === id && e.name === node.name);
    const details = [
      ...(entity?.properties ?? []).map(propertyLabel),
      ...(node.type === "cluster" ? [`${node.minPoints}+ within ${node.maxDistance}`] : []),
    ];
    const label = withDetails(node.display_name, details);
    pills.push(label);
    return `(${label})`;
  };

  const mentioned = new Set(edges.flatMap((e) => [e.source, e.target]));
  const clauses: string[] = [
    ...edges.map((edge) => {
      if (edge.type === "distance") {
        const source = pill(edge.source);
        if (edge.negate) return `${source} with no ${pill(edge.target)} within ${edge.value}`;
        if (edge.min_count !== undefined || edge.max_count !== undefined)
          return `${source} with ${countText(edge)} ${pill(edge.target)} within ${edge.value}`;
        const lead = edge.direction
          ? ` ${edge.direction} of `
          : edge.min_value
            ? ` ${edge.min_value} to ${edge.value} from `
            : ` within ${edge.value} of `;
        const target = pill(edge.target);
        return `${source}${lead}${target}${edge.direction ? `, within ${edge.value}` : ""}`;
      }
      if (edge.type === "intersects") return `${pill(edge.source)} meeting or crossing ${pill(edge.target)}`;
      return `${pill(edge.source)} containing ${pill(edge.target)}`;
    }),
    ...nodes.filter((node) => !mentioned.has(node.id)).map((node) => pill(node.id)),
  ];

  const place = areaPhrase(area);
  const joined = clauses.map((c, i) => `${i > 0 ? (i === clauses.length - 1 ? " and " : ", ") : ""}${c}`).join("");
  return { pills, place, text: `Searching for ${joined} ${place}` };
};
