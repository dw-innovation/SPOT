-- Runs once, when the PostGIS volume is created: the two benchmark databases.
-- osm_prod: imported like production (SPOT-osm2pgsql-docker's filter.lua, 47 keys).
-- osm_full: all tags, one `planet` table (import/spot_full.lua).
CREATE DATABASE osm_prod;
CREATE DATABASE osm_full;
\c osm_prod
CREATE EXTENSION IF NOT EXISTS postgis;
\c osm_full
CREATE EXTENSION IF NOT EXISTS postgis;
