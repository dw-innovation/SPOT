-- The `planet` view the query API reads (TABLE_VIEW=planet), over the three tables that
-- SPOT-osm2pgsql-docker's filter.lua writes. Production's own definition is not in any
-- repository; this is the plainest one that gives the API its columns
-- (node_id, primitive_type, tags, geom). It does not cast geom, so each branch keeps its
-- GiST index. The `boundaries` table is not part of it.
CREATE OR REPLACE VIEW planet AS
    SELECT node_id, 'node'::text AS primitive_type, tags, geom FROM nodes
    UNION ALL
    SELECT way_id, 'way'::text, tags, geom FROM ways
    UNION ALL
    SELECT relation_id, 'relation'::text, tags, geom FROM relations;
ANALYZE nodes;
ANALYZE ways;
ANALYZE relations;
