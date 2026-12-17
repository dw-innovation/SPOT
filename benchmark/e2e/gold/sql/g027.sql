-- g027: pharmacies within 200m of a bank in Ohrid
-- {area} = the recorded outline of the area, {utm} = its UTM zone
WITH area AS MATERIALIZED (SELECT {area} AS g),
n0 AS MATERIALIZED (SELECT p.primitive_type || '/' || p.node_id AS osm_id, p.geom FROM planet p, area WHERE ST_Intersects(p.geom, area.g) AND ((lower((tags->>'amenity')) = lower('pharmacy') OR lower('pharmacy') = ANY(regexp_split_to_array(lower((tags->>'amenity')), '\s*;\s*'))) OR (lower((tags->>'shop')) = lower('chemist') OR lower('chemist') = ANY(regexp_split_to_array(lower((tags->>'shop')), '\s*;\s*'))) OR (lower((tags->>'shop')) = lower('drugstore') OR lower('drugstore') = ANY(regexp_split_to_array(lower((tags->>'shop')), '\s*;\s*'))))),
u0 AS MATERIALIZED (SELECT osm_id AS uid, geom, ARRAY[osm_id] AS members FROM n0),
n1 AS MATERIALIZED (SELECT p.primitive_type || '/' || p.node_id AS osm_id, p.geom FROM planet p, area WHERE ST_Intersects(p.geom, area.g) AND ((lower((tags->>'amenity')) = lower('bank') OR lower('bank') = ANY(regexp_split_to_array(lower((tags->>'amenity')), '\s*;\s*'))) OR (lower((tags->>'amenity')) = lower('money_transfer') OR lower('money_transfer') = ANY(regexp_split_to_array(lower((tags->>'amenity')), '\s*;\s*'))))),
u1 AS MATERIALIZED (SELECT osm_id AS uid, geom, ARRAY[osm_id] AS members FROM n1),
g0 AS MATERIALIZED (SELECT DISTINCT u0.uid AS k0, u1.uid AS k1 FROM u0, u1 WHERE u0.geom && ST_Expand(u1.geom, 0.004) AND ST_DWithin(u0.geom::geography, u1.geom::geography, 200.0) AND u0.uid <> u1.uid),
result AS (SELECT 0 AS node, uid, members FROM u0 WHERE uid IN (SELECT k0 FROM g0) UNION ALL SELECT 1 AS node, uid, members FROM u1 WHERE uid IN (SELECT k1 FROM g0))
SELECT json_build_object('ids', coalesce((SELECT json_object_agg(node, ids) FROM (SELECT node, json_agg(DISTINCT m ORDER BY m) AS ids FROM result, unnest(members) m GROUP BY node) a), '{}'), 'units', coalesce((SELECT json_object_agg(node, n) FROM (SELECT node, count(DISTINCT uid) AS n FROM result GROUP BY node) b), '{}'));
