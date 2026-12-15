import type { MultiPolygon, Polygon } from "geojson";
import _ from "lodash";

import { FilterNode, LogicFilter, SpotQuery } from "@/types/spotQuery";

import { parseLength } from "./units";

export const updateSearchGeometry = (
  spotQuery: SpotQuery,
  value: Polygon | MultiPolygon
): SpotQuery => {
  if (spotQuery.area.type === "area") {
    return {
      ...spotQuery,
      area: {
        ...spotQuery.area,
        geometry: value,
      },
    };
  }
  return spotQuery;
};

export const updateSearchBbox = (
  spotQuery: SpotQuery,
  value: number[]
): SpotQuery => ({
  ...spotQuery,
  area: {
    ...spotQuery.area,
    type: "bbox",
    bbox: value,
  },
});

export const updateSearchAreaName = (
  spotQuery: SpotQuery,
  value: string
): SpotQuery => {
  if (spotQuery.area.type === "area") {
    return {
      ...spotQuery,
      area: {
        ...spotQuery.area,
        value: value,
      },
    };
  } else {
    return spotQuery;
  }
};

// The path of the node with this id. Ids are not positions: the NLP API
// leaves out objects it finds no tags for, so ids can run 0, 2. Undefined
// when no node has the id.
const nodePath = (
  spotQuery: SpotQuery,
  nodeId: number,
  pathString?: string
): string | undefined => {
  const index = spotQuery.nodes.findIndex((node) => node.id === nodeId);
  if (index < 0) return undefined;
  return pathString ? `nodes[${index}].${pathString}` : `nodes[${index}]`;
};

export const updateNodeDisplayName = (
  spotQuery: SpotQuery,
  nodeId: number,
  displayName: string
): SpotQuery => {
  const fullPath = nodePath(spotQuery, nodeId, "name");
  if (!fullPath) return spotQuery;
  const clonedSpotQuery = _.cloneDeep(spotQuery);
  _.set(clonedSpotQuery, fullPath, displayName);

  return clonedSpotQuery;
};

export const addRuleOrGroup = (
  spotQuery: SpotQuery,
  nodeId: number,
  pathString: string,
  newObject: object
): SpotQuery => {
  const fullPath = nodePath(spotQuery, nodeId, pathString);
  if (!fullPath) return spotQuery;
  const clonedSpotQuery = _.cloneDeep(spotQuery);

  const arrayAtPath = _.get(clonedSpotQuery, fullPath);

  if (!Array.isArray(arrayAtPath)) {
    _.set(clonedSpotQuery, fullPath, [newObject]);
  } else {
    arrayAtPath.push(newObject);
  }

  return clonedSpotQuery;
};

export const removeRuleOrGroup = (
  spotQuery: SpotQuery,
  nodeId: number,
  pathString: string
): SpotQuery => {
  const fullPath = nodePath(spotQuery, nodeId, pathString);
  if (!fullPath) return spotQuery;
  const clonedSpotQuery = _.cloneDeep(spotQuery);

  const pathArray = _.toPath(fullPath);

  let parentPath = pathArray.slice(0, -1).join(".");
  let lastPathElement = pathArray[pathArray.length - 1];

  if (lastPathElement === "and" || lastPathElement === "or") {
    parentPath = pathArray.slice(0, -2).join(".");

    lastPathElement = pathArray[pathArray.length - 2];
  }
  const index = parseInt(lastPathElement, 10);

  const parent = _.get(clonedSpotQuery, parentPath);

  if (Array.isArray(parent) && !isNaN(index)) {
    parent.splice(index, 1);
    _.set(clonedSpotQuery, parentPath, parent);
  }

  return clonedSpotQuery;
};

// Turns an "and" group into an "or" group or back, in place. `pathString`
// ends with the group's operator, e.g. "filters[0].and[1].or".
export const switchOperatorAtPath = (
  spotQuery: SpotQuery,
  nodeId: number,
  pathString: string
): SpotQuery => {
  const fullPath = nodePath(spotQuery, nodeId, pathString);
  if (!fullPath) return spotQuery;

  const pathArray = _.toPath(fullPath);
  const operator = pathArray[pathArray.length - 1];
  if (operator !== "and" && operator !== "or") return spotQuery;

  const groupPath = pathArray.slice(0, -1);
  const elements = _.get(spotQuery, fullPath);
  if (!Array.isArray(elements)) return spotQuery;

  // Replace the group object where it stands. Removing it and writing the
  // switched operator at the same index merged it into the next element
  // whenever the group was not the last one.
  const switchedOperator = operator === "and" ? "or" : "and";
  const clonedSpotQuery = _.cloneDeep(spotQuery);
  _.set(clonedSpotQuery, groupPath, {
    [switchedOperator]: _.cloneDeep(elements),
  });

  return clonedSpotQuery;
};

export const updateRuleValue = (
  spotQuery: SpotQuery,
  nodeId: number,
  pathString: string,
  keyToUpdate: string,
  newValue: any
): SpotQuery => {
  const fullPath = nodePath(spotQuery, nodeId, `${pathString}.${keyToUpdate}`);
  if (!fullPath) return spotQuery;
  const clonedSpotQuery = _.cloneDeep(spotQuery);
  _.set(clonedSpotQuery, fullPath, newValue);

  return clonedSpotQuery;
};

/** What the editor's "+ group" adds: a group with one rule to fill in. */
export const NEW_GROUP = (): LogicFilter => ({
  and: [{ key: "", operator: "=", value: "" }],
});

const isGroup = (filter: FilterNode): filter is LogicFilter =>
  "and" in filter || "or" in filter;

const filterProblems = (filters: FilterNode[], name: string): string[] =>
  filters.flatMap((filter) => {
    if (isGroup(filter)) {
      const elements = filter.and ?? filter.or ?? [];
      return elements.length === 0
        ? [`${name}: a group has no rules`]
        : filterProblems(elements, name);
    }
    const problems: string[] = [];
    if (!filter.key?.trim()) problems.push(`${name}: a rule has no OSM key`);
    if (!filter.value?.trim()) {
      problems.push(`${name}: a rule has no OSM value (***any*** for any value)`);
    }
    return problems;
  });

/**
 * What would make the query API refuse the editor's query, one line each.
 * Empty means Apply may run it (the API still validates it first).
 */
export const findQueryProblems = (spotQuery: SpotQuery): string[] =>
  spotQuery.nodes.flatMap((node) => {
    const name = node.name || `object ${node.id}`;
    const problems = filterProblems(node.filters ?? [], name);
    if (node.type === "cluster") {
      if (!Number.isInteger(node.minPoints) || node.minPoints < 1) {
        problems.push(`${name}: min. points must be a whole number of at least 1`);
      }
      if (parseLength(node.maxDistance) === null) {
        problems.push(
          `${name}: max. distance must be a distance such as 50 m or 0.5 km`
        );
      }
    }
    return problems;
  });

/**
 * Sets a cluster's min. points or max. distance from the editor's field.
 * Min. points becomes a whole number; anything else is kept as NaN so the
 * check above names it instead of the old value running unnoticed.
 */
export const updateClusterSetting = (
  spotQuery: SpotQuery,
  nodeId: number,
  field: "minPoints" | "maxDistance",
  raw: string
): SpotQuery => {
  const index = spotQuery.nodes.findIndex((node) => node.id === nodeId);
  const node = spotQuery.nodes[index];
  if (!node || node.type !== "cluster") return spotQuery;

  const value =
    field === "minPoints"
      ? /^\s*\d+\s*$/.test(raw)
        ? parseInt(raw, 10)
        : NaN
      : raw;
  const nodes = [...spotQuery.nodes];
  nodes[index] = { ...node, [field]: value };
  return { ...spotQuery, nodes };
};
