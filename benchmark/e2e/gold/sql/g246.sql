-- g246: illuminated football pitches in Bonn
-- {area} = the recorded outline of the area, {utm} = its UTM zone
WITH area AS MATERIALIZED (SELECT {area} AS g),
n0 AS MATERIALIZED (SELECT p.primitive_type || '/' || p.node_id AS osm_id, p.geom FROM planet p, area WHERE ST_Intersects(p.geom, area.g) AND (((lower((tags->>'sport')) = lower('soccer') OR lower('soccer') = ANY(regexp_split_to_array(lower((tags->>'sport')), '\s*;\s*'))) OR (lower((tags->>'sport')) = lower('futsal') OR lower('futsal') = ANY(regexp_split_to_array(lower((tags->>'sport')), '\s*;\s*'))) OR (lower((tags->>'club')) = lower('soccer') OR lower('soccer') = ANY(regexp_split_to_array(lower((tags->>'club')), '\s*;\s*')))) AND ((lower((tags->>'lit')) = lower('yes') OR lower('yes') = ANY(regexp_split_to_array(lower((tags->>'lit')), '\s*;\s*')))))),
u0 AS MATERIALIZED (SELECT osm_id AS uid, geom, ARRAY[osm_id] AS members FROM n0),
result AS (SELECT 0 AS node, uid, members FROM u0)
SELECT json_build_object('ids', coalesce((SELECT json_object_agg(node, ids) FROM (SELECT node, json_agg(DISTINCT m ORDER BY m) AS ids FROM result, unnest(members) m GROUP BY node) a), '{}'), 'units', coalesce((SELECT json_object_agg(node, n) FROM (SELECT node, count(DISTINCT uid) AS n FROM result GROUP BY node) b), '{}'));
