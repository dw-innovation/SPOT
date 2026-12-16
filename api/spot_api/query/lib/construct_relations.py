from collections import defaultdict
from .errors import SpotQueryError
from .utils import distance_to_meters
from . import finer_terms
import os
from psycopg2 import sql

def get_max_nodes_per_set():
    """
    Maximum number of distinct result rows returned per set (subquery),
    configurable via the MAX_NODES_PER_SET environment variable (default: 500).
    One extra row is fetched per set so callers can detect that a set was
    truncated. Read lazily so values loaded from .env via load_dotenv() are
    picked up regardless of import order.
    """
    return int(os.getenv("MAX_NODES_PER_SET", 500))


# Name of the CTE holding the rows that take part in a relation, and aliases
# used around it. Node CTEs are named after the numeric node id and aliased
# n0, n1, ... by their place in the query (`node_aliases`), so these stay clear of both.
MATCHED_CTE = "__matched"
MATCHED_ALIAS = "__m"
MATCHED_ROW_ALIAS = "__row"


def node_aliases(nodes):
    """The SQL alias of each node: n0, n1, ... in the order of the nodes.

    Node names used to be the aliases: a node named "__m" or "__row" clashed with the aliases
    below, and PostgreSQL cuts identifiers at 63 bytes, so two long names with the same start
    were one table. The names stay what the result calls each set.
    """
    return {node["id"]: f"n{index}" for index, node in enumerate(nodes)}


def edge_distance(edge, id_to_name):
    """The distance of a "distance" edge in metres.

    Raises:
      SpotQueryError: "invalidDistance", naming the two nodes, if the value is not a distance.
    """
    try:
        return distance_to_meters(edge.get("value"))
    except SpotQueryError as error:
        raise error.where(
            f"the distance between '{id_to_name.get(edge.get('source'))}' and "
            f"'{id_to_name.get(edge.get('target'))}'"
        )


def construct_edge_condition(edge, id_to_name, id_to_alias):
    """Build the SQL join condition for one edge of the graph.

    Args:
      edge (dict): `{"source": <node_id>, "target": <node_id>, "type": ...}`,
        plus `"value"` (e.g. "50m", "0.2km") when the type is "distance".
      id_to_name (dict): Maps node ids to node names (for error messages).
      id_to_alias (dict): Maps node ids to their SQL aliases (`node_aliases`).

    Returns:
      psycopg2.sql.Composed: `ST_DWithin(...)` for a "distance" edge, `ST_Intersects(source,
      target)` for an "intersects" edge (they meet or cross), `ST_Covers(source,
      target)` for a "contains" edge: the source (the park) covers the target (the
      playground), boundary included, on the stored geometries (WGS84: a test of position,
      which a projection would only blur at the outline). It used to be a symmetric `ST_Intersects`, so a
      playground that only touched or overlapped the park counted, and so did the reverse.

    Raises:
      ValueError: If the edge has an unknown type.
      SpotQueryError: If a distance edge's value is not a distance.
    """
    source_alias = sql.Identifier(id_to_alias[edge["source"]])
    target_alias = sql.Identifier(id_to_alias[edge["target"]])

    if edge["type"] == "distance":
        # Geometries are already projected to UTM, so ST_DWithin measures
        # metres. An H3 pre-filter used to narrow the candidate pairs first,
        # but the h3 extension is not installed on the database, which made
        # every query with a distance relation fail outright.
        distance = sql.Literal(edge_distance(edge, id_to_name))
        within = sql.SQL(
            "ST_DWithin({source_alias}.transformed_geom, {target_alias}.transformed_geom, {distance})"
        ).format(
            source_alias=source_alias,
            target_alias=target_alias,
            distance=distance,
        )
        extra = []
        if edge.get("min_value") is not None:
            # At least this far apart (a distance that is a ring, not a disc)
            try:
                minimum = sql.Literal(distance_to_meters(edge["min_value"]))
            except SpotQueryError as error:
                raise error.where("the minimum distance of the relation")
            extra.append(sql.SQL("NOT ST_DWithin({s}.transformed_geom, {t}.transformed_geom, {m})").format(
                s=source_alias, t=target_alias, m=minimum))
        if edge.get("direction") is not None:
            extra.append(finer_terms.direction_sql(edge, source_alias, target_alias))   # CAP-c9
        return sql.SQL(" AND ").join([within] + extra) if extra else within

    if edge["type"] == "contains":
        return sql.SQL(
            "ST_Covers({source_alias}.geom, {target_alias}.geom)"
        ).format(source_alias=source_alias, target_alias=target_alias)

    if edge["type"] == "intersects":
        # two objects that meet or cross: a street and the river it crosses, a bridge over a river, two
        # streets at a corner. Without direction; on the stored geometries, like "contains".
        return sql.SQL(
            "ST_Intersects({source_alias}.geom, {target_alias}.geom)"
        ).format(source_alias=source_alias, target_alias=target_alias)

    raise ValueError("unknownEdgeType")


def order_joins(nodes, edges, id_to_name, id_to_alias):
    """Group the nodes connected by edges and put each group in a joinable order.

    Each group is a connected component of the graph. Within a group every node
    after the first is connected to at least one node before it, so it can be
    joined with an ON clause that only refers to nodes already in the FROM
    list. Nodes without any edge are in no group.

    Args:
      nodes (list[dict]): The nodes of the graph.
      edges (list[dict]): The edges of the graph.
      id_to_name (dict): Maps node ids to node names.
      id_to_alias (dict): Maps node ids to their SQL aliases.

    Returns:
      list[list[tuple]]: One list per group, holding `(node_id, conditions)` in
      join order. `conditions` are the SQL conditions of all edges between that
      node and the nodes before it; it is empty for the first node of a group.
    """
    neighbours = defaultdict(list)
    for edge in edges:
        if edge["source"] == edge["target"]:
            raise ValueError("selfReferencingEdge")

        if not finer_terms.is_joined(edge):
            continue   # "none within", "at most n": a condition on the source (`count_conditions`)
        condition = construct_edge_condition(edge, id_to_name, id_to_alias)
        neighbours[edge["source"]].append((edge["target"], condition))
        neighbours[edge["target"]].append((edge["source"], condition))

    node_ids = [node["id"] for node in nodes]
    placed = set()
    groups = []

    for start_id in node_ids:
        if start_id in placed or start_id not in neighbours:
            continue

        group = [(start_id, [])]
        placed.add(start_id)
        members = {start_id}

        while True:
            # The next node that has an edge to a node already in the group.
            next_id = next(
                (
                    node_id
                    for node_id in node_ids
                    if node_id not in placed
                    and any(other in members for other, _ in neighbours.get(node_id, []))
                ),
                None,
            )
            if next_id is None:
                break

            conditions = [
                condition
                for other, condition in neighbours[next_id]
                if other in members
            ]
            group.append((next_id, conditions))
            placed.add(next_id)
            members.add(next_id)

        groups.append(group)

    return groups


COUNT_ALIAS = "__c"


def count_conditions(spot_query, id_to_name, id_to_alias):
    """{source node id: [SQL conditions]} for the edges that ask for none, or for so many:
    `NOT EXISTS` of a target in the relation, or a count of them between the bounds. The conditions are on the
    source's alias, so they sit in the join of its group, or on its own rows when it has no join."""
    found = defaultdict(list)
    for edge in spot_query.get("edges", []) or []:
        bounds = finer_terms.count_bounds(edge)
        if bounds is None:
            continue
        aliases = dict(id_to_alias)
        aliases[edge["target"]] = COUNT_ALIAS
        relation = construct_edge_condition(edge, id_to_name, aliases)
        target = sql.Identifier(str(edge["target"]))
        low, high = bounds
        if (low, high) == (0, 0):
            condition = sql.SQL("NOT EXISTS (SELECT 1 FROM {t} {c} WHERE {rel})").format(
                t=target, c=sql.Identifier(COUNT_ALIAS), rel=relation)
        else:
            condition = sql.SQL("(SELECT count(*) FROM {t} {c} WHERE {rel}) >= {low}").format(
                t=target, c=sql.Identifier(COUNT_ALIAS), rel=relation, low=sql.Literal(low))
            if high is not None:
                condition += sql.SQL(" AND (SELECT count(*) FROM {t} {c} WHERE {rel}) <= {high}").format(
                    t=target, c=sql.Identifier(COUNT_ALIAS), rel=relation, high=sql.Literal(high))
        found[edge["source"]].append(condition)
    return found


def construct_matched_query(group, id_to_name, id_to_alias, where=()):
    """Build the query that joins one group of related nodes.

    The join runs once and emits, for every combination of rows that satisfies
    all relations, one `(set_name, osm_ids)` row per node. Only these keys are
    carried through the join and deduplicated; geometry and tags are looked up
    afterwards.

    Args:
      group (list[tuple]): `(node_id, conditions)` in join order, as returned by
        `order_joins`.
      id_to_name (dict): Maps node ids to node names (the set names).
      id_to_alias (dict): Maps node ids to their SQL aliases.

    Returns:
      psycopg2.sql.Composed: A `SELECT DISTINCT set_name, osm_ids ...` query.
    """
    first_id, _ = group[0]
    from_clause = sql.SQL("{id} {alias}").format(
        id=sql.Identifier(str(first_id)),
        alias=sql.Identifier(id_to_alias[first_id]),
    )

    joins = [
        sql.SQL("JOIN {id} {alias} ON {conditions}").format(
            id=sql.Identifier(str(node_id)),
            alias=sql.Identifier(id_to_alias[node_id]),
            conditions=sql.SQL(" AND ").join(conditions),
        )
        for node_id, conditions in group[1:]
    ]

    keys = [
        sql.SQL("({set_name}::text, {alias}.osm_ids)").format(
            set_name=sql.Literal(id_to_name[node_id]),
            alias=sql.Identifier(id_to_alias[node_id]),
        )
        for node_id, _ in group
    ]

    return sql.SQL(
        """
                SELECT DISTINCT {row}.set_name, {row}.osm_ids
                FROM {from_clause}
                {joins}
                CROSS JOIN LATERAL (VALUES {keys}) AS {row}(set_name, osm_ids){where}"""
    ).format(
        where=sql.SQL("\n                WHERE ") + sql.SQL(" AND ").join(where) if where else sql.SQL(""),
        row=sql.Identifier(MATCHED_ROW_ALIAS),
        from_clause=from_clause,
        joins=sql.SQL(" ").join(joins),
        keys=sql.SQL(", ").join(keys),
    )


def edge_kinds(spot_query):
    """{node id: the kinds of edge ("distance", "contains", "intersects") it is on}, for the nodes that have edges.

    The indexes a node needs when its objects are put in a temporary table (`lib/constructor.py`):
    "distance" reads `transformed_geom`, "contains" and "intersects" read `geom`.
    """
    kinds = defaultdict(set)
    for edge in spot_query.get("edges", []) or []:
        for end in (edge.get("source"), edge.get("target")):
            kinds[end].add(edge.get("type"))
    return kinds


def construct_relations(spot_query):
    """Build the SQL that relates the node CTEs of a graph and selects the result.

    Nodes are the CTEs built by `construct_ctes` (named after the node id), and
    edges describe spatial relations between them. Supported relations:

    - `"distance"`: Uses `ST_DWithin(source.transformed_geom, target.transformed_geom, meters)`
      where the distance is parsed and normalized to meters via `distance_to_meters`.
    - `"contains"`: Uses `ST_Covers(source.geom, target.geom)`: the
      source contains the target (direction kept, see `clean_spot_query`).
    - `"intersects"`: Uses `ST_Intersects(source.geom, target.geom)`: the two share a point
      (they cross, touch or overlap); no direction.

    A row of a node that has edges is part of the result if there is a
    combination of rows, one from each node it is connected to directly or
    indirectly, that satisfies all relations between them. A node without edges
    contributes all of its rows.

    The query is built in two steps:

    1. A `__matched` CTE joins each group of connected nodes once and keeps the
       distinct `(set_name, osm_ids)` of the rows taking part.
    2. The final SELECT reads `set_name`, `osm_ids`, `geom`, `tags` and
       `primitive_type` for those rows from the node CTEs, adds the nodes
       without edges, and cuts every set at `MAX_NODES_PER_SET` + 1 rows.

    The join used to run once per node, and its output was deduplicated by
    grouping on the geometry and the tags of every joined row. Now it runs
    once, and what gets deduplicated is a pair of short values.

    Args:
      spot_query (dict):
        A graph-like specification with the following shape:
        ```
        {
          "nodes": [
            {"id": <int|str>, "name": <str>}, ...
          ],
          "edges": [
            {
              "source": <node_id>,
              "target": <node_id>,
              "type": "distance" | "contains" | "intersects",
              # required when type == "distance"; examples: "50m", "0.2km"
              "value": <str|number>
            },
            ...
          ]
        }
        ```
        Notes:
        - Each `nodes[i]["id"]` is the name of that node's CTE (cast to text).
        - Each `nodes[i]["name"]` is the set name of that node's rows; its SQL alias is
          `n<i>` (`node_aliases`).

    Returns:
      tuple[list, psycopg2.sql.Composed]:
        The CTEs to add to the node CTEs (empty if the graph has no edges), and
        the final SELECT. `construct_query_from_graph` puts them together.

    Raises:
      ValueError: If an edge references the same source and target node
        (`"selfReferencingEdge"`) or has an unknown type (`"unknownEdgeType"`).

    Implementation details:
      - Uses `psycopg2.sql.Identifier` and `psycopg2.sql.Literal` to avoid SQL injection.
      - A node CTE with edges is referenced twice, by the join and by the final
        SELECT. PostgreSQL therefore materializes it, so its filter runs once
        and `ST_Transform` is evaluated once per row, not once per compared pair.
    """
    edges = spot_query.get(
        "edges", []
    ) or []  # Get edges from input map relation, set to empty list if not found
    nodes = spot_query.get("nodes", None)  # Get nodes from input map relation

    # Creating a mapping from node IDs to node names
    id_to_name = {node["id"]: node["name"] for node in nodes}
    id_to_alias = node_aliases(nodes)

    groups = order_joins(nodes, edges, id_to_name, id_to_alias)
    related_ids = {node_id for group in groups for node_id, _ in group}
    counted = count_conditions(spot_query, id_to_name, id_to_alias)
    # a node that is only the target of "none within" or "at most n" edges is not a result of its own
    only_asked_about = {edge["target"] for edge in edges if not finer_terms.is_joined(edge)} - related_ids

    ctes = []
    if groups:
        matched = sql.SQL(" UNION ALL ").join(
            construct_matched_query(
                group, id_to_name, id_to_alias,
                [c for node_id, _ in group for c in counted.get(node_id, [])])
            for group in groups
        )
        ctes.append(
            sql.SQL("{matched} AS ({query})").format(
                matched=sql.Identifier(MATCHED_CTE), query=matched
            )
        )

    # One SELECT per node
    final_queries = []

    for node in nodes:
        query_part = sql.SQL(
            """
                    SELECT
                        {type}::text AS set_name,
                        {name_alias}.osm_ids,
                        {name_alias}.geom,
                        {name_alias}.tags,
                        {name_alias}.primitive_type
                    FROM {id} {name_alias}"""
        ).format(
            type=sql.Literal(node["name"]),
            name_alias=sql.Identifier(id_to_alias[node["id"]]),
            id=sql.Identifier(str(node["id"])),
        )

        if node["id"] in only_asked_about:
            query_part += sql.SQL(" WHERE false")
        elif node["id"] not in related_ids and counted.get(node["id"]):
            query_part += sql.SQL(" WHERE ") + sql.SQL(" AND ").join(counted[node["id"]])
        if node["id"] in related_ids:
            # Keep only the rows that take part in the node's relations
            query_part += sql.SQL(
                """
                    JOIN {matched} {m}
                        ON {m}.set_name = {type} AND {m}.osm_ids = {name_alias}.osm_ids"""
            ).format(
                matched=sql.Identifier(MATCHED_CTE),
                m=sql.Identifier(MATCHED_ALIAS),
                type=sql.Literal(node["name"]),
                name_alias=sql.Identifier(id_to_alias[node["id"]]),
            )

        if node.get("top"):
            query_part += finer_terms.top_sql(node, sql.Identifier(id_to_alias[node["id"]]))   # CAP-c13
        final_queries.append(query_part)

    # Each set is cut where it is made, not afterwards: with a LIMIT inside every branch PostgreSQL
    # stops reading a set at MAX_NODES_PER_SET + 1 rows, instead of numbering every row of every set
    # (ROW_NUMBER() OVER (PARTITION BY set_name)) and keeping the first ones. Node names are unique,
    # so a branch is a set. Which rows a cut set keeps was arbitrary before and still is.
    limit = sql.Literal(get_max_nodes_per_set() + 1)
    union = sql.SQL(" UNION ALL ").join(
        sql.SQL("(SELECT * FROM ({query}) AS branch LIMIT {limit})").format(query=query_part, limit=limit)
        for query_part in final_queries
    )
    final_query = sql.SQL(
        """
            SELECT
                limited.set_name,
                limited.osm_ids,
                limited.geom,
                limited.tags,
                limited.primitive_type
            FROM ({query}) AS limited;"""
    ).format(query=union)
    return ctes, final_query
