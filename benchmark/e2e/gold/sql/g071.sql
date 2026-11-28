-- g071: churches taller than 20 m in Köln
-- {area} = the recorded outline of the area, {utm} = its UTM zone
WITH area AS MATERIALIZED (SELECT {area} AS g),
n0 AS MATERIALIZED (SELECT p.primitive_type || '/' || p.node_id AS osm_id, p.geom FROM planet p, area WHERE ST_Intersects(p.geom, area.g) AND (((lower((tags->>'building')) = lower('church') OR lower('church') = ANY(regexp_split_to_array(lower((tags->>'building')), '\s*;\s*'))) OR (lower((tags->>'historic')) = lower('church') OR lower('church') = ANY(regexp_split_to_array(lower((tags->>'historic')), '\s*;\s*'))) OR ((lower((tags->>'amenity')) = lower('place_of_worship') OR lower('place_of_worship') = ANY(regexp_split_to_array(lower((tags->>'amenity')), '\s*;\s*'))) AND (lower((tags->>'religion')) = lower('christian') OR lower('christian') = ANY(regexp_split_to_array(lower((tags->>'religion')), '\s*;\s*'))))) AND (pg_temp.metres((tags->>'height')) > 20.0))),
u0 AS MATERIALIZED (SELECT osm_id AS uid, geom, ARRAY[osm_id] AS members FROM n0),
result AS (SELECT 0 AS node, uid, members FROM u0)
SELECT json_build_object('ids', coalesce((SELECT json_object_agg(node, ids) FROM (SELECT node, json_agg(DISTINCT m ORDER BY m) AS ids FROM result, unnest(members) m GROUP BY node) a), '{}'), 'units', coalesce((SELECT json_object_agg(node, n) FROM (SELECT node, count(DISTINCT uid) AS n FROM result GROUP BY node) b), '{}'));
