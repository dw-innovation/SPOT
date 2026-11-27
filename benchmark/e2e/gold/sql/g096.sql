-- g096: cafes with Café in their name in Bonn
-- {area} = the recorded outline of the area, {utm} = its UTM zone
WITH area AS MATERIALIZED (SELECT {area} AS g),
n0 AS MATERIALIZED (SELECT p.primitive_type || '/' || p.node_id AS osm_id, p.geom FROM planet p, area WHERE ST_Intersects(p.geom, area.g) AND (((lower((tags->>'amenity')) = lower('cafe') OR lower('cafe') = ANY(regexp_split_to_array(lower((tags->>'amenity')), '\s*;\s*'))) OR (lower((tags->>'shop')) = lower('coffee') OR lower('coffee') = ANY(regexp_split_to_array(lower((tags->>'shop')), '\s*;\s*')))) AND ((strpos(lower((tags->>'name')), lower('Café')) > 0) OR (strpos(lower((tags->>'brand')), lower('Café')) > 0) OR (strpos(lower((tags->>'short_name')), lower('Café')) > 0) OR (strpos(lower((tags->>'name:en')), lower('Café')) > 0) OR (strpos(lower((tags->>'int_name')), lower('Café')) > 0) OR (strpos(lower((tags->>'official_name')), lower('Café')) > 0)))),
u0 AS MATERIALIZED (SELECT osm_id AS uid, geom, ARRAY[osm_id] AS members FROM n0),
result AS (SELECT 0 AS node, uid, members FROM u0)
SELECT json_build_object('ids', coalesce((SELECT json_object_agg(node, ids) FROM (SELECT node, json_agg(DISTINCT m ORDER BY m) AS ids FROM result, unnest(members) m GROUP BY node) a), '{}'), 'units', coalesce((SELECT json_object_agg(node, n) FROM (SELECT node, count(DISTINCT uid) AS n FROM result GROUP BY node) b), '{}'));
