-- g187: bus shelters in Bonn
-- {area} = the recorded outline of the area, {utm} = its UTM zone
WITH area AS MATERIALIZED (SELECT {area} AS g),
n0 AS MATERIALIZED (SELECT p.primitive_type || '/' || p.node_id AS osm_id, p.geom FROM planet p, area WHERE ST_Intersects(p.geom, area.g) AND ((lower((tags->>'amenity')) = lower('shelter') OR lower('shelter') = ANY(regexp_split_to_array(lower((tags->>'amenity')), '\s*;\s*'))) AND (lower((tags->>'shelter_type')) = lower('public_transport') OR lower('public_transport') = ANY(regexp_split_to_array(lower((tags->>'shelter_type')), '\s*;\s*'))))),
u0 AS MATERIALIZED (SELECT osm_id AS uid, geom, ARRAY[osm_id] AS members FROM n0),
result AS (SELECT 0 AS node, uid, members FROM u0)
SELECT json_build_object('ids', coalesce((SELECT json_object_agg(node, ids) FROM (SELECT node, json_agg(DISTINCT m ORDER BY m) AS ids FROM result, unnest(members) m GROUP BY node) a), '{}'), 'units', coalesce((SELECT json_object_agg(node, n) FROM (SELECT node, count(DISTINCT uid) AS n FROM result GROUP BY node) b), '{}'));
