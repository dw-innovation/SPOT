-- g084: a fountain on a square in Aachen
-- {area} = the recorded outline of the area, {utm} = its UTM zone
WITH area AS MATERIALIZED (SELECT {area} AS g),
n0 AS MATERIALIZED (SELECT p.primitive_type || '/' || p.node_id AS osm_id, p.geom FROM planet p, area WHERE ST_Intersects(p.geom, area.g) AND ((lower((tags->>'place')) = lower('square') OR lower('square') = ANY(regexp_split_to_array(lower((tags->>'place')), '\s*;\s*'))))),
u0 AS MATERIALIZED (SELECT osm_id AS uid, geom, ARRAY[osm_id] AS members FROM n0),
n1 AS MATERIALIZED (SELECT p.primitive_type || '/' || p.node_id AS osm_id, p.geom FROM planet p, area WHERE ST_Intersects(p.geom, area.g) AND ((lower((tags->>'amenity')) = lower('fountain') OR lower('fountain') = ANY(regexp_split_to_array(lower((tags->>'amenity')), '\s*;\s*'))) OR (lower((tags->>'man_made')) = lower('water_well') OR lower('water_well') = ANY(regexp_split_to_array(lower((tags->>'man_made')), '\s*;\s*'))) OR (lower((tags->>'man_made')) = lower('water_tap') OR lower('water_tap') = ANY(regexp_split_to_array(lower((tags->>'man_made')), '\s*;\s*'))) OR (lower((tags->>'natural')) = lower('spring') OR lower('spring') = ANY(regexp_split_to_array(lower((tags->>'natural')), '\s*;\s*'))))),
u1 AS MATERIALIZED (SELECT osm_id AS uid, geom, ARRAY[osm_id] AS members FROM n1),
g0 AS MATERIALIZED (SELECT DISTINCT u0.uid AS k0, u1.uid AS k1 FROM u0, u1 WHERE ST_Covers(u0.geom, u1.geom) AND u0.uid <> u1.uid),
result AS (SELECT 0 AS node, uid, members FROM u0 WHERE uid IN (SELECT k0 FROM g0) UNION ALL SELECT 1 AS node, uid, members FROM u1 WHERE uid IN (SELECT k1 FROM g0))
SELECT json_build_object('ids', coalesce((SELECT json_object_agg(node, ids) FROM (SELECT node, json_agg(DISTINCT m ORDER BY m) AS ids FROM result, unnest(members) m GROUP BY node) a), '{}'), 'units', coalesce((SELECT json_object_agg(node, n) FROM (SELECT node, count(DISTINCT uid) AS n FROM result GROUP BY node) b), '{}'));
