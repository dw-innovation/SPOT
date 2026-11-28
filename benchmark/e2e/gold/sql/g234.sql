-- g234: bars in Köln that are open on Friday at 23:30
-- {area} = the recorded outline of the area, {utm} = its UTM zone
WITH area AS MATERIALIZED (SELECT {area} AS g),
n0 AS MATERIALIZED (SELECT p.primitive_type || '/' || p.node_id AS osm_id, p.geom FROM planet p, area WHERE ST_Intersects(p.geom, area.g) AND (((lower((tags->>'amenity')) = lower('bar') OR lower('bar') = ANY(regexp_split_to_array(lower((tags->>'amenity')), '\s*;\s*'))) OR (lower((tags->>'amenity')) = lower('pub') OR lower('pub') = ANY(regexp_split_to_array(lower((tags->>'amenity')), '\s*;\s*'))) OR (lower((tags->>'amenity')) = lower('biergarten') OR lower('biergarten') = ANY(regexp_split_to_array(lower((tags->>'amenity')), '\s*;\s*')))) AND ((tags->>'opening_hours') IS NOT NULL AND spot_open_at((tags->>'opening_hours'), 4, 1410) IS TRUE))),
u0 AS MATERIALIZED (SELECT osm_id AS uid, geom, ARRAY[osm_id] AS members FROM n0),
result AS (SELECT 0 AS node, uid, members FROM u0)
SELECT json_build_object('ids', coalesce((SELECT json_object_agg(node, ids) FROM (SELECT node, json_agg(DISTINCT m ORDER BY m) AS ids FROM result, unnest(members) m GROUP BY node) a), '{}'), 'units', coalesce((SELECT json_object_agg(node, n) FROM (SELECT node, count(DISTINCT uid) AS n FROM result GROUP BY node) b), '{}'));
