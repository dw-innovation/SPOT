-- Run after every import (the image's default command does): the `planet` view the SPOT query
-- API reads (its TABLE_VIEW, default planet), the indexes on tags, and fresh statistics.
-- Idempotent. Needs the tables data/filter.lua writes: nodes, ways, relations (boundaries is
-- not part of the view).
--
-- The view has the columns the query API reads: node_id (the OSM id of the node, way or
-- relation), primitive_type ('node', 'way', 'relation'), tags (jsonb) and geom (EPSG:4326).
-- It does not cast geom, so each branch keeps its own GiST index (osm2pgsql creates one per
-- table). The GIN indexes (jsonb_ops) serve `tags ? key` and `tags @> '{"key": "value"}'`;
-- on a large import they take a while to build.

CREATE OR REPLACE VIEW planet AS
    SELECT node_id, 'node'::text AS primitive_type, tags, geom FROM nodes
    UNION ALL
    SELECT way_id, 'way'::text, tags, geom FROM ways
    UNION ALL
    SELECT relation_id, 'relation'::text, tags, geom FROM relations;

CREATE INDEX IF NOT EXISTS nodes_tags_gin ON nodes USING gin (tags);
CREATE INDEX IF NOT EXISTS ways_tags_gin ON ways USING gin (tags);
CREATE INDEX IF NOT EXISTS relations_tags_gin ON relations USING gin (tags);

ANALYZE nodes;
ANALYZE ways;
ANALYZE relations;
