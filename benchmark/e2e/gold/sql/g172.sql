-- g172: bus route 106 in Köln
-- {area} = the recorded outline of the area, {utm} = its UTM zone
WITH area AS MATERIALIZED (SELECT {area} AS g),
n0 AS MATERIALIZED (SELECT p.primitive_type || '/' || p.node_id AS osm_id, p.geom FROM planet p, area WHERE ST_Intersects(p.geom, area.g) AND (((lower((tags->>'route')) = lower('bus') OR lower('bus') = ANY(regexp_split_to_array(lower((tags->>'route')), '\s*;\s*'))) OR (lower((tags->>'route')) = lower('trolleybus') OR lower('trolleybus') = ANY(regexp_split_to_array(lower((tags->>'route')), '\s*;\s*')))) AND ((strpos(lower((tags->>'name')), lower('Bus 106')) > 0) OR (strpos(lower((tags->>'brand')), lower('Bus 106')) > 0) OR (strpos(lower((tags->>'short_name')), lower('Bus 106')) > 0) OR (strpos(lower((tags->>'name:en')), lower('Bus 106')) > 0) OR (strpos(lower((tags->>'int_name')), lower('Bus 106')) > 0) OR (strpos(lower((tags->>'official_name')), lower('Bus 106')) > 0)))),
u0 AS MATERIALIZED (SELECT osm_id AS uid, geom, ARRAY[osm_id] AS members FROM n0),
result AS (SELECT 0 AS node, uid, members FROM u0)
SELECT json_build_object('ids', coalesce((SELECT json_object_agg(node, ids) FROM (SELECT node, json_agg(DISTINCT m ORDER BY m) AS ids FROM result, unnest(members) m GROUP BY node) a), '{}'), 'units', coalesce((SELECT json_object_agg(node, n) FROM (SELECT node, count(DISTINCT uid) AS n FROM result GROUP BY node) b), '{}'));
