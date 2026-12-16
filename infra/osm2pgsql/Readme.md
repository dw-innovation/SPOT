# OSM2PGSQL Docker Image
This Docker image imports OpenStreetMap data into a PostgreSQL/PostGIS database for SPOT, with
osm2pgsql 2.x and the flex script `data/filter.lua`, and then creates the `planet` view the SPOT
query API reads (`sql/planet.sql`).

## What is imported
- Objects with at least one key of `data/allowed_tags.txt` (one key per line), with only those
  keys. Administrative boundaries also go, with all their tags, into `boundaries`.
- `nodes`: points. `ways`: a closed way with area tags (`area=yes`, `building`, `landuse`,
  `amenity`, `leisure`, `natural=water`, ...: the list `AREA_KEYS` in `filter.lua`) is a polygon,
  every other way a line (roads, rivers, fences, roundabouts). `relations`: `type=multipolygon`
  and `type=boundary` as (multi)polygons with their holes, `type=route` and `type=waterway` as
  lines; other relation types are skipped.
- `sql/planet.sql`: the view `planet (node_id, primitive_type, tags, geom)` over `nodes`, `ways`
  and `relations`, a GIN index on `tags` per table (osm2pgsql creates the GiST index on `geom`),
  and `ANALYZE`. It is idempotent; on a large import the GIN indexes take a while.

## Quick Start
1. Build the Docker image: `docker build -t osm2pgsql .` (on Linux, `--network host` if the
   build cannot reach the Debian mirrors otherwise).
2. Put the extract into `./data` and run the image:
   `docker run --network host -e PGHOST=localhost -e PGPASSWORD=... -e PGDATABASE=osmberlin -e PBF_PATH=/data/berlin-latest.osm.pbf -v $(pwd)/data:/data osm2pgsql`
   This imports the extract with the script and allow list of `/data` (the image has a copy of
   both; a mounted folder replaces them) and then runs `sql/planet.sql`.

## Environment Variables
- `PBF_PATH`: the OSM file(s) inside the container, separated by spaces. Default: /data/data.osm.pbf
- `LUA_SCRIPT_PATH`: the flex script. Default: /data/filter.lua
- `SPOT_ALLOWED_TAGS`: the allow list the script reads. Default: /data/allowed_tags.txt
- `PLANET_SQL`: the SQL run after the import. Default: /sql/planet.sql
- `SPEED_SQL`: the SQL run after `PLANET_SQL`: the indexes of the query API's speed work (`spot_tag_tokens` and
  pg_trgm indexes on the name keys, see the file's comments; it needs the `pg_trgm` extension, which PostGIS images
  have). Default: /sql/speed.sql; empty: none. It builds the largest indexes of the import: minutes on an extract of
  a region, longer on a large one. Each token index carries a stamp of the function's source; an index whose stamp is
  not the current source's (the function's body changed, or the index is older than the stamp) is rebuilt with `REINDEX`
  and a notice, so a changed `spot_tag_tokens` never leaves an index that silently misses rows (the first run on an
  index made before the stamp rebuilds it once).
- `OSM2PGSQL_PROCESSES`: osm2pgsql's `--number-processes`. Default: 1
- `PGHOST`: the host of the PostgreSQL server. Default: host.docker.internal
- `PGPORT`: its port. Default: 5432
- `PGUSER`: PostgreSQL user. Default: postgres
- `PGPASSWORD`: PostgreSQL password. No default: pass it at run time.
- `PGDATABASE`: The name of the PostgreSQL database. Default: osm_db

## Custom Execution
- `docker run ... osm2pgsql planet-sql` runs only `sql/planet.sql` and `sql/speed.sql` (for example after an
  import run by hand); `speed-sql` only the second, which is safe to run again at any time (after a new list of
  name keys, or on a database that was imported without it).
- Any other arguments go to osm2pgsql itself, as before:
```bash
docker run -v $(pwd)/data:/data -e PGPASSWORD=... osm2pgsql -H host.docker.internal -U postgres -d osmberlin -O flex -S /data/filter.lua /data/berlin-latest.osm.pbf
```
  Then run `planet-sql` (or `psql -f sql/planet.sql`) yourself: osm2pgsql alone does not create
  the view.

The default run drops the `planet` view before osm2pgsql replaces the tables and creates it again
at the end, so the database has no view while the import runs. To import without a gap, import
into another database (or schema), check it, and switch the query API over.

The image pins Debian 13 by digest and osm2pgsql by package version (build argument
`OSM2PGSQL_VERSION`, default `2.1.1+ds-*`, so a Debian point update still installs). `filter.lua` needs osm2pgsql 1.7 or later.

## Tests
`tests/test_import.py` imports an invented extract (`tests/data/sample.osm`) into a throw-away
database and checks the tables, the view and the image's default command:
```bash
docker build --network host -t spot-osm2pgsql:test .
IMPORT_TEST_DB=postgresql://postgres:<password>@127.0.0.1:5432/postgres \
  uv run --no-project --python 3.12 --with pytest --with psycopg2-binary python -m pytest -q tests
```
`IMPORT_TEST_DB` is a PostGIS server's `postgres` database (the tests create and drop
`spot_import_test_<random>` there; unset, they are skipped); `IMPORT_TEST_IMAGE` names another
image to test. The image runs with the host network.

## Notes
- Ensure the PostgreSQL server is accessible from the Docker container. The default host host.docker.internal assumes a local PostgreSQL server when using Docker for Desktop.
- Ensure you have initialized the PostgreSQL database with the PostGIS extension to handle spatial data.
- Set the network host correctly if you're on linux: `docker run --network="host" -e PGHOST=localhost ...`
