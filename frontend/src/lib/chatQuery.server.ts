import pluralize from "pluralize";

import { COLOUR_BUNDLES } from "@/lib/const/spotColours";
import { serviceAuthHeaders } from "@/lib/serviceToken.server";
import { msLeft, tagSearchTimeoutMs, TagSearchUnavailableError } from "@/lib/upstreamTimeout";
import { ChatEntity, ChatProperty, ChatQuery } from "@/types/chatQuery";
import { Edge, Filter, FilterNode, SpotQuery } from "@/types/spotQuery";

/**
 * Converts a query from the SPOT Chat API into a SpotQuery.
 *
 * The chat API returns entities and properties by name only ("cafe",
 * "cuisine = italian"). The OSM filters are looked up in SPOT's tag search,
 * the same way the Central NLP API does it in adopt_generation.py.
 */

type TagSearchResult = { imr: FilterNode[] };

export class ChatQueryConversionError extends Error {}

const TAG_SEARCH_URL =
  process.env.SPOT_TAG_SEARCH_URL || "https://tags.findthatspot.io/api/search";

// The time the whole conversion may take: set per call of chatQueryToSpotQuery (a deadline, Date.now()).
const searchTag = async (word: string, deadline?: number): Promise<TagSearchResult[]> => {
  // A lookup waits at most its own limit and at most what is left of the route's budget.
  const own = tagSearchTimeoutMs();
  const wait = deadline === undefined ? own : Math.min(own, msLeft(deadline));
  if (wait <= 0) {
    throw new TagSearchUnavailableError("The time for this request ran out before the tag search was asked");
  }
  const params = new URLSearchParams({ word, limit: "1", detail: "false" });
  // A tag search that is down, slow or answers something that is not JSON is the tag search's
  // fault (a 503 tagSearchUnavailable), not an unknown error.
  let response: Response;
  try {
    response = await fetch(`${TAG_SEARCH_URL}?${params}`, {
      headers: serviceAuthHeaders(),
      signal: AbortSignal.timeout(wait),
    });
  } catch (e) {
    throw new TagSearchUnavailableError(
      `Tag search did not answer: ${e instanceof Error ? e.name : "error"}`
    );
  }
  if (!response.ok) {
    throw new TagSearchUnavailableError(`Tag search failed (${response.status})`);
  }
  return response.json().catch(() => {
    throw new TagSearchUnavailableError("Tag search answered something that is not JSON");
  });
};

// British and other spellings of the colour words the bundles write in US
// English, as the tag search's colour lookup reads them.
const COLOUR_SPELLINGS: Record<string, string> = {
  grey: "gray",
  greyish: "grayish",
  colour: "color",
  aluminium: "aluminum",
};

// A colour as the bundles write their descriptors: lower case, hyphens and
// underscores as spaces, single spaces, "grey" as "gray".
export const normaliseColour = (colour: string): string =>
  colour
    .toLowerCase()
    .replace(/[-_]/g, " ")
    .split(/\s+/)
    .filter(Boolean)
    .map((word) => COLOUR_SPELLINGS[word] ?? word)
    .join(" ");

// The OSM colour values of a colour: its bundle's, found by the normalised
// colour or else by its last word ("dark grey" finds gray, "dark-blue" blue);
// a colour no bundle knows is searched as written, in lower case, as the
// NLP API does. "grey" used to find no bundle and searched only "grey".
export const colourValues = (colour: string): string[] => {
  const key = colour.trim().toLowerCase();
  const normalised = normaliseColour(colour);
  const words = normalised.split(" ");
  const candidates =
    words.length > 1 ? [normalised, words[words.length - 1]] : [normalised];
  for (const candidate of candidates) {
    const bundle = COLOUR_BUNDLES.find(({ descriptors }) =>
      descriptors.includes(candidate)
    );
    if (bundle) return bundle.values;
  }
  return [key];
};

const isFilter = (node: FilterNode): node is Filter => "key" in node;

const buildPropertyFilter = async (
  property: ChatProperty,
  deadline?: number
): Promise<FilterNode> => {
  const [result] = await searchTag(property.name, deadline);
  const block = result?.imr?.[0];
  if (!block) {
    throw new ChatQueryConversionError(
      `No OSM tags found for the property '${property.name}'`
    );
  }
  const tags = ("or" in block ? block.or : "and" in block ? block.and : [
    block,
  ])!.filter(isFilter);

  if (property.operator === undefined) return { or: tags };

  const operator = (property.operator || "=") as Filter["operator"];
  const value = property.value ?? "";

  if (tags.length === 1) return { ...tags[0], operator, value };

  const isColour = tags[0]?.key.includes("colour");
  const values = isColour ? colourValues(value) : [value];
  return {
    or: values.flatMap((v) =>
      tags.map((tag) => ({ ...tag, operator, value: v }))
    ),
  };
};

// The tag filters of one object name, as a list that stands for "all of these".
const filtersOfName = async (
  name: string,
  deadline?: number
): Promise<FilterNode[]> => {
  const [result] = await searchTag(name, deadline);
  if (!result?.imr?.length) {
    throw new ChatQueryConversionError(`No OSM tags found for '${name}'`);
  }
  return result.imr;
};

const asOneNode = (filters: FilterNode[]): FilterNode =>
  filters.length === 1 ? filters[0] : { and: filters };

const buildFilters = async (entity: ChatEntity, deadline?: number): Promise<FilterNode[]> => {
  let filters = await filtersOfName(entity.name, deadline);
  if (entity.alternatives?.length) {
    // "a cafe or a bar" is one object that is either: the filters of each name in one "or"
    const others = await Promise.all(
      entity.alternatives.map((name) => filtersOfName(name, deadline))
    );
    filters = [{ or: [asOneNode(filters), ...others.map(asOneNode)] }];
  }
  if (entity.name.startsWith("brand:")) {
    const brand = entity.name.replace("brand:", "");
    filters = filters.map((item) =>
      "or" in item && item.or
        ? {
            or: item.or.map((sub) =>
              isFilter(sub) && sub.value === "***example***"
                ? { ...sub, value: brand }
                : sub
            ),
          }
        : item
    );
  }

  if (entity.properties?.length) {
    const propertyFilters = await Promise.all(
      entity.properties.map((property) => buildPropertyFilter(property, deadline))
    );
    return [{ and: [filters[0], ...propertyFilters] }];
  }

  const hasLogic = filters.some((f) => "and" in f || "or" in f);
  return hasLogic ? filters : [{ and: filters }];
};

const displayName = (name: string) => {
  const plural = pluralize.isSingular(name) ? pluralize(name) : name;
  return plural.replace(/^brand:/, "");
};

// The query API rejects two nodes of the same name (duplicateNodeNames), which the
// chat writes for "a bakery next to another bakery" or alternatives ("either a
// McDonald's or a Burger King": restaurant, restaurant). The second becomes
// "bakery 2", the next free number after that; case does not count (as the
// NLP API's adopt_generation does).
export const uniqueNodeNames = <T extends { name: string }>(nodes: T[]): T[] => {
  const taken = new Set(nodes.map((node) => node.name.toLowerCase()));
  const seen = new Set<string>();
  return nodes.map((node) => {
    let { name } = node;
    if (seen.has(name.toLowerCase())) {
      let number = 2;
      while (taken.has(`${node.name} ${number}`.toLowerCase())) number += 1;
      name = `${node.name} ${number}`;
      taken.add(name.toLowerCase());
    }
    seen.add(name.toLowerCase());
    return name === node.name ? node : { ...node, name };
  });
};

/**
 * The chat's area as an imr.v2 area by name, before it is looked up: a
 * place, a circle around a point, a band along a line, several places
 *, or the map view (its box comes later).
 */
export const chatAreaToSpotArea = (area: ChatQuery["area"]): SpotQuery["area"] => {
  if (area.type === "area") {
    return { type: "area", value: area.value, ...(area.part ? { part: area.part } : {}) };
  }
  if (area.type === "circle" || area.type === "along") {
    return { type: area.type, value: area.value, radius: area.radius };
  }
  if (area.type === "areas") {
    return {
      type: "areas",
      areas: area.values.map((value) => ({ type: "area" as const, value })),
    };
  }
  return { type: "bbox", bbox: [] };
};

export const chatQueryToSpotQuery = async (
  query: ChatQuery,
  deadline?: number
): Promise<SpotQuery> => {
  const area = chatAreaToSpotArea(query.area);

  const nodes = await Promise.all(
    query.entities.map(async (entity) => {
      const common = {
        id: entity.id,
        name: entity.name,
        display_name: [entity.name, ...(entity.alternatives ?? [])].map(displayName).join(" or "),
        filters: await buildFilters(entity, deadline),
        ...(entity.size && Object.keys(entity.size).length ? { size: entity.size } : {}),
        ...(entity.top ? { top: entity.top } : {}),
      };
      return entity.type === "cluster"
        ? {
            ...common,
            type: "cluster" as const,
            minPoints: entity.minPoints ?? 2,
            maxDistance: entity.maxDistance ?? "",
          }
        : { ...common, type: "nwr" as const };
    })
  );

  // The chat API writes relations in SpotQuery's edge format already.
  const edges = (query.relations ?? []) as Edge[];

  return { area, nodes: uniqueNodeNames(nodes), edges };
};
