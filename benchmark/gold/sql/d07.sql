-- d07: playgrounds in Bonn / only those inside a park
-- {area} = the recorded outline of the area, {utm} = its UTM zone
WITH area AS MATERIALIZED (SELECT {area} AS g),
n0 AS MATERIALIZED (SELECT p.primitive_type || '/' || p.node_id AS osm_id, p.geom FROM planet p, area WHERE ST_Intersects(p.geom, area.g) AND ((lower((tags->>'landuse')) = lower('recreation_ground') OR lower('recreation_ground') = ANY(regexp_split_to_array(lower((tags->>'landuse')), '\s*;\s*'))) OR (lower((tags->>'landuse')) = lower('village_green') OR lower('village_green') = ANY(regexp_split_to_array(lower((tags->>'landuse')), '\s*;\s*'))) OR (lower((tags->>'leisure')) = lower('park') OR lower('park') = ANY(regexp_split_to_array(lower((tags->>'leisure')), '\s*;\s*'))) OR (lower((tags->>'leisure')) = lower('common') OR lower('common') = ANY(regexp_split_to_array(lower((tags->>'leisure')), '\s*;\s*'))))),
u0 AS MATERIALIZED (SELECT osm_id AS uid, geom, ARRAY[osm_id] AS members FROM n0),
n1 AS MATERIALIZED (SELECT p.primitive_type || '/' || p.node_id AS osm_id, p.geom FROM planet p, area WHERE ST_Intersects(p.geom, area.g) AND ((lower((tags->>'leisure')) = lower('playground') OR lower('playground') = ANY(regexp_split_to_array(lower((tags->>'leisure')), '\s*;\s*'))) OR (tags ? 'playground'))),
u1 AS MATERIALIZED (SELECT osm_id AS uid, geom, ARRAY[osm_id] AS members FROM n1),
g0 AS MATERIALIZED (SELECT DISTINCT u0.uid AS k0, u1.uid AS k1 FROM u0, u1 WHERE ST_Covers(u0.geom, u1.geom) AND u0.uid <> u1.uid),
result AS (SELECT 0 AS node, uid, members FROM u0 WHERE uid IN (SELECT k0 FROM g0) UNION ALL SELECT 1 AS node, uid, members FROM u1 WHERE uid IN (SELECT k1 FROM g0))
SELECT json_build_object('ids', coalesce((SELECT json_object_agg(node, ids) FROM (SELECT node, json_agg(DISTINCT m ORDER BY m) AS ids FROM result, unnest(members) m GROUP BY node) a), '{}'), 'units', coalesce((SELECT json_object_agg(node, n) FROM (SELECT node, count(DISTINCT uid) AS n FROM result GROUP BY node) b), '{}'));
