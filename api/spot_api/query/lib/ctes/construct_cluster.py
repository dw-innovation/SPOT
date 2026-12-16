import os
from ...request_state import g
from ..errors import SpotQueryError
from ..utils import distance_to_meters
from .construct_where_clause import construct_cte_where_clause
from psycopg2 import sql


def construct_cluster_cte(node):
    """The node's CTE: `<id> AS (<its query>)`; see `construct_cluster_query` for what it selects."""
    return sql.SQL("{set_id} AS ({q})").format(
        set_id=sql.Identifier(str(node.get("id", "id"))),
        q=construct_cluster_query(node),
    )


def construct_cluster_query(node):
    """
    Constructs a SQL Common Table Expression (CTE) that performs spatial clustering
    using the DBSCAN algorithm on OSM features.

    This function:
      - Converts clustering parameters to meters.
      - Constructs a SQL CTE that clusters spatial features using PostGIS's
        `ST_ClusterDBSCAN`.
      - Computes centroids and collects relevant metadata for each cluster.

    Args:
        node (dict): A dictionary defining the node configuration. Expected keys:
            - "maxDistance" (str or float): Max distance for DBSCAN, defaults to "50".
            - "minPoints" (int): Minimum number of points to form a cluster, defaults to 2.
            - "id" (str): Unique ID for the cluster set.
            - "name" (str): Human-readable name of the cluster set.
            - "filters" (list): List of filter conditions to be applied.

    Returns:
        psycopg2.sql.Composed: A SQL statement defining the CTE for clustering.

    Raises:
        SpotQueryError: "invalidDistance" if maxDistance is not a distance (a 400 at the
            routes; it used to be printed and turned into an empty query, a 500).

    Notes:
        - Uses the current UTM zone from `g.utm`.
        - One row per DBSCAN cluster: the centroid of its members, their ids (sorted), the tags
          all members share with the same value, and their primitive type ("mixed" when they
          differ). Rows used to be grouped by cluster, tags and type, so a cluster of benches
          of which one had `backrest=yes` came out as two "clusters" smaller than minPoints,
          and the members came in no fixed order.
    """
    eps = node.get("maxDistance", "50")
    try:
        eps_in_meters = float(distance_to_meters(eps))
    except SpotQueryError as error:
        raise error.where(f"maxDistance of the cluster '{node.get('name')}'")
    # 3.0 counts as an integer in JSON and passes the schema, but PostGIS's minpoints takes
    # no numeric value
    min_points = int(node.get("minPoints", 2))
    set_id = node.get("id", "id")
    set_name = node.get("name", "name")
    cluster_name = f"cluster_{set_id}_{set_name}".replace(" ", "_")
    filters = construct_cte_where_clause(node.get("filters", []))

    query = sql.SQL(
        """WITH filtered AS (
            SELECT
                node_id,
                geom,
                ST_Transform(geom, {utm}) AS transformed_geom,
                tags,
                primitive_type
            FROM {table_view}
            WHERE
                {filters}
        ),
        clusters AS (
            SELECT
                -- Clustering the whole filtered set rather than per H3
                -- cell: partitioning used to split clusters that straddled
                -- a cell boundary. Ordered by object, so the same data gives
                -- the same clusters and members every time.
                ST_ClusterDBSCAN(transformed_geom, eps := {eps}, minpoints := {min_pts})
                    OVER (ORDER BY primitive_type, node_id) AS cluster_id,
                node_id,
                geom,
                transformed_geom,
                tags,
                primitive_type
            FROM filtered
        ),
        grouped AS (
            -- one row per cluster, whatever tags its members have
            SELECT
                cluster_id,
                ST_Centroid(ST_Collect(geom)) AS geom,
                ARRAY_AGG(primitive_type || '/' || node_id::text ORDER BY primitive_type, node_id) AS osm_ids,
                ST_Centroid(ST_Collect(transformed_geom)) AS transformed_geom,
                JSONB_AGG(tags ORDER BY primitive_type, node_id) AS member_tags,
                CASE WHEN COUNT(DISTINCT primitive_type) = 1 THEN MIN(primitive_type) ELSE 'mixed' END
                    AS primitive_type
            FROM clusters
            WHERE cluster_id IS NOT NULL
            GROUP BY cluster_id
        )
        SELECT
            'cluster_' || {cluster_name} || '_' || cluster_id::text AS id,
            geom,
            osm_ids,
            {set_id} AS set_id,
            {set_name} AS set_name,
            transformed_geom,
            -- the tags every member has, with the same value
            COALESCE(
                (SELECT JSONB_OBJECT_AGG(tag.key, tag.value)
                 FROM JSONB_EACH(member_tags -> 0) AS tag
                 WHERE NOT EXISTS (
                     SELECT 1 FROM JSONB_ARRAY_ELEMENTS(member_tags) AS member
                     WHERE member -> tag.key IS DISTINCT FROM tag.value)),
                '{{}}'::jsonb) AS tags,
            primitive_type
        FROM grouped"""
    ).format(
        utm=sql.Literal(g.utm),
        eps=sql.Literal(eps_in_meters),
        min_pts=sql.Literal(min_points),
        cluster_name=sql.Literal(cluster_name),
        table_view=sql.Identifier(os.getenv("TABLE_VIEW")),
        filters=filters,
        set_id=sql.Literal(set_id),
        set_name=sql.Literal(set_name),
    )

    return query
