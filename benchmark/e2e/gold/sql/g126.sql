-- g126: cafes with outdoor seating in Bonn
-- {area} = the recorded outline of the area, {utm} = its UTM zone
WITH area AS MATERIALIZED (SELECT {area} AS g),
n0 AS MATERIALIZED (SELECT p.primitive_type || '/' || p.node_id AS osm_id, p.geom FROM planet p, area WHERE ST_Intersects(p.geom, area.g) AND (((lower((tags->>'amenity')) = lower('cafe') OR lower('cafe') = ANY(regexp_split_to_array(lower((tags->>'amenity')), '\s*;\s*'))) OR (lower((tags->>'shop')) = lower('coffee') OR lower('coffee') = ANY(regexp_split_to_array(lower((tags->>'shop')), '\s*;\s*')))) AND ((lower((tags->>'leisure')) = lower('outdoor_seating') OR lower('outdoor_seating') = ANY(regexp_split_to_array(lower((tags->>'leisure')), '\s*;\s*'))) OR (lower((tags->>'outdoor_seating')) = lower('yes') OR lower('yes') = ANY(regexp_split_to_array(lower((tags->>'outdoor_seating')), '\s*;\s*')))))),
u0 AS MATERIALIZED (SELECT osm_id AS uid, geom, ARRAY[osm_id] AS members FROM n0),
result AS (SELECT 0 AS node, uid, members FROM u0)
SELECT json_build_object('ids', coalesce((SELECT json_object_agg(node, ids) FROM (SELECT node, json_agg(DISTINCT m ORDER BY m) AS ids FROM result, unnest(members) m GROUP BY node) a), '{}'), 'units', coalesce((SELECT json_object_agg(node, n) FROM (SELECT node, count(DISTINCT uid) AS n FROM result GROUP BY node) b), '{}'));
