-- g053: five restaurants within 100 m of each other in Bonn
-- {area} = the recorded outline of the area, {utm} = its UTM zone
WITH area AS MATERIALIZED (SELECT {area} AS g),
n0 AS MATERIALIZED (SELECT p.primitive_type || '/' || p.node_id AS osm_id, p.geom FROM planet p, area WHERE ST_Intersects(p.geom, area.g) AND ((lower((tags->>'amenity')) = lower('restaurant') OR lower('restaurant') = ANY(regexp_split_to_array(lower((tags->>'amenity')), '\s*;\s*'))) OR (lower((tags->>'amenity')) = lower('food_court') OR lower('food_court') = ANY(regexp_split_to_array(lower((tags->>'amenity')), '\s*;\s*'))) OR (lower((tags->>'amenity')) = lower('fast_food') OR lower('fast_food') = ANY(regexp_split_to_array(lower((tags->>'amenity')), '\s*;\s*'))) OR ((tags ? 'amenity') AND (lower((tags->>'fast_food')) = lower('cafeteria') OR lower('cafeteria') = ANY(regexp_split_to_array(lower((tags->>'fast_food')), '\s*;\s*')))))),
c0 AS MATERIALIZED (SELECT osm_id, geom, ST_ClusterDBSCAN(ST_Transform(geom, {utm}), eps := 100.0, minpoints := 5) OVER () AS cid FROM n0),
u0 AS MATERIALIZED (SELECT 'cluster/0/' || cid AS uid, ST_Centroid(ST_Collect(geom)) AS geom, array_agg(osm_id) AS members FROM c0 WHERE cid IS NOT NULL GROUP BY cid),
result AS (SELECT 0 AS node, uid, members FROM u0)
SELECT json_build_object('ids', coalesce((SELECT json_object_agg(node, ids) FROM (SELECT node, json_agg(DISTINCT m ORDER BY m) AS ids FROM result, unnest(members) m GROUP BY node) a), '{}'), 'units', coalesce((SELECT json_object_agg(node, n) FROM (SELECT node, count(DISTINCT uid) AS n FROM result GROUP BY node) b), '{}'));
