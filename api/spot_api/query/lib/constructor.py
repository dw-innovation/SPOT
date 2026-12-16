from .ctes.construct import construct_cte, construct_ctes, construct_node_query
from .construct_relations import construct_relations, edge_kinds
from psycopg2 import sql

"""
Build a complete SQL query (WITH CTEs + JOINed relations) from a graph spec.

This module orchestrates two steps:
1) `construct_ctes(spot_query)` generates Common Table Expressions (CTEs) for all nodes.
2) `construct_relations(spot_query)` generates the CTE that relates those nodes and
   the main SELECT.

The result is a single `psycopg2.sql` composed query ready for execution.
"""

def construct_query_from_graph(spot_query):
    """Compose a full SQL query from a graph-like `spot_query` (one statement, CTEs only).

    `construct_plan` is what the service runs; this is its query without the temporary tables,
    the text `/get-pg-query` returns and a database without `CREATE TEMP` rights can run.

    Args:
      spot_query (dict): A graph specification that includes:
        - nodes: list of {"id": <int|str>, "name": <str>}
        - edges: list of {"source": <node_id>, "target": <node_id>, "type": <str>, ...}
        The exact schema must satisfy the expectations of `construct_ctes` and
        `construct_relations`.
    Returns:
      psycopg2.sql.Composed: The composed SQL query.
    Raises:
      SpotQueryError: (a ValueError) for a value the query cannot use, e.g. a distance
        without a known unit; the routes answer it with a 400 and its message. Any other
        exception is a bug and propagates as well: errors used to be printed and turned into
        `None`, which the database then refused as "can't execute an empty query" (a 500
        that hid the reason).
    """
    return construct_plan(spot_query, temp_tables=False)[1]


TEMP_PREFIX = "__t"


def construct_plan(spot_query, temp_tables=False):
    """The statements of a search: `(setup, query)`.

    `setup` is a list of statements to run first, in the same transaction; `query` is the
    `WITH ... SELECT` that gives the rows. Without temporary tables `setup` is empty and `query`
    is what `construct_query_from_graph` returns.

    With `temp_tables`, every node that takes part in a relation is selected once into a
    temporary table (`ON COMMIT DROP`) with GiST indexes on the geometry its relations read
    (`transformed_geom` for a distance, `geom` for "contains") and `ANALYZE`d, and its CTE
    becomes a plain read of that table. The join of the relations then probes an index
    instead of comparing every pair of rows of two materialised CTEs. The rows, and therefore the
    answer, are the same. A node without a relation stays a CTE: it is read once, and stops at
    its row limit.

    Args:
      spot_query (dict): As for `construct_query_from_graph`.
      temp_tables (bool): Make the related nodes temporary tables.

    Returns:
      tuple[list, psycopg2.sql.Composed]: The setup statements and the query.
    """
    nodes = spot_query["nodes"]
    kinds = edge_kinds(spot_query)
    setup, ctes = [], []
    for position, node in enumerate(nodes):
        if not (temp_tables and kinds.get(node["id"])):
            ctes.append(construct_cte(node))
            continue
        table = sql.Identifier(f"{TEMP_PREFIX}{position}")
        setup.append(sql.SQL("CREATE TEMP TABLE {table} ON COMMIT DROP AS {query}").format(
            table=table, query=construct_node_query(node)))
        if "distance" in kinds[node["id"]]:
            setup.append(sql.SQL("CREATE INDEX ON {table} USING gist (transformed_geom)").format(table=table))
        if kinds[node["id"]] & {"contains", "intersects"}:
            setup.append(sql.SQL("CREATE INDEX ON {table} USING gist (geom)").format(table=table))
        setup.append(sql.SQL("ANALYZE {table}").format(table=table))
        ctes.append(sql.SQL("{id} AS NOT MATERIALIZED (SELECT * FROM {table})").format(
            id=sql.Identifier(str(node["id"])), table=table))

    # Construct the relations (JOINs) based on the intermediate representation
    relation_ctes, relations = construct_relations(spot_query)

    # Combine all CTEs with the SQL WITH clause
    combined_ctes = sql.SQL("WITH ") + sql.SQL(", ").join(ctes + relation_ctes)

    # Combine CTEs and relations to form the final query
    return setup, sql.SQL(" ").join([combined_ctes, relations])
