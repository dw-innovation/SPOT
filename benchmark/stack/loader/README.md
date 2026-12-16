# The SPOT loader

Loads the whole OSM data of one or more extracts (`.osm.pbf`) into PostGIS, in the table the SPOT
query API reads: every tagged node, way and relation with all of its tags, no tag filter. The
benchmark's database `osm_full` is its output (`e2e/stack.sh import`), so every measurement of the
benchmark runs on it. It is not production's importer, which is unknown; it fills the same
interface, written down below, so the two can be compared (`spotdb.py diff`).

    e2e/stack.sh import full          # load osm_full from the pinned extracts (stack.sh runs it again by
                                      # itself when the loader's files changed since the last load)
    e2e/stack.sh check osm_full       # does the database meet the contract below
    e2e/stack.sh dbdiff osm_full <db> # compare two databases (rows per kind, keys, sampled tags)

Any other PostGIS (11 or later with PostGIS 3) works the same way, through the image:

    docker build --network host -t spot-lodestar-loader stack/loader
    docker run --rm --network host -e PGHOST=... -e PGPORT=... -e PGUSER=... -e PGPASSWORD=... \
        -e PGDATABASE=osm -v /path/to/extracts:/osm:ro spot-lodestar-loader /osm/germany.osm.pbf

`load.sh` (the image's entrypoint) runs osm2pgsql 2.x (Debian 13's, pinned) with `spot_loader.lua`,
then `sql/speed.sql` (the indexes of the query API's speed work; a byte-identical copy of the query
API's `app/tests/data/speed.sql`, compared by `python -m e2e schema` and the tests), `ANALYZE`, and
writes a stamp into `spot_loader` (the loader's version, a hash of its three files without the SQL's comment lines; osm2pgsql's
version; the inputs with their sha256; the seconds). `load.sh sql` runs the SQL alone again,
`load.sh version` prints the version. Settings: `LOADER_PROCESSES` (default 4), `LOADER_SLIM`,
`LOADER_SLIM_ABOVE_MB`, `LOADER_CACHE_MB`, `LOADER_FLAT_NODES`, `SPOT_LOADER_OTHER_RELATIONS` (see
`load.sh` and below). A database whose `planet` is a view (another importer's) is left alone: the
loader stops with exit 2.

## The contract (what the query API reads)

The query API reads one table or view, named by its setting `TABLE_VIEW` (default `planet`), with
these columns; any importer that fills them works:

| column | type | meaning |
|---|---|---|
| `node_id` | `bigint` | the OSM id of the node, way or relation (the name is historical) |
| `primitive_type` | `text` | `node`, `way` or `relation` |
| `tags` | `jsonb` | the object's tags as one JSON object of strings, `{"amenity": "cafe", "name": "Café"}` |
| `geom` | `geometry`, SRID 4326 | the object's geometry in WGS 84 (lon, lat) |

- One row per OSM object: `(primitive_type, node_id)` is unique. An object without tags has no row.
- Geometry per kind: a node is a `POINT`; a way a `LINESTRING`, or a `POLYGON` when it is closed and
  its tags make it an area (the area rules in `spot_loader.lua`, as iD and JOSM have them); a
  relation `type=multipolygon|boundary` a `POLYGON` or `MULTIPOLYGON` with its holes, `type=route|waterway`
  a `LINESTRING` or `MULTILINESTRING` (its ways merged), any other type a `GEOMETRYCOLLECTION` of its
  node members (points) and way members (lines). The query API reads any of them: distances on
  every kind, "contains" with polygons as the container, the area test on every kind.
- What the queries use: `tags->>key` and `tags ? key` for the filters, `geom` for the search area,
  distances (`ST_Transform` to the area's UTM zone) and "contains" (`ST_Covers`), and
  `primitive_type || '/' || node_id` as the object's id in the answer (`node/123`).
- Indexes: a GiST index on `geom` (on every table behind a view) is required in practice: every
  query reads its area through it. Recommended: a GIN index on `tags` (`jsonb_ops`, for "has the
  key"), and `sql/speed.sql`, which adds the `spot_tag_tokens(tags)` GIN index for "=" and seven
  pg_trgm indexes for "~" on the name keys and an eighth on `spot_name_text(tags)` (every name key of an object,
  the query API's name test reads `alt_name` and `name:*` from it), and a GIN index on
  `spot_ref_tokens(tags)` (road and line numbers in `ref` and the other `*_ref` keys); the query API checks for the
  token index and the names index itself (`TAG_TOKENS=auto`, `NAME_MATCH=auto`) and runs without them, slower
  or reading the key `name` alone.
- A view is fine: the GitHub importer (`SPOT-osm2pgsql-docker`) makes `planet` a `UNION ALL` view
  over `nodes`, `ways` and `relations`. `spotdb.py check --view <name>` reads another name.

Checked by `spotdb.py check <db> [--view planet] [--full]` (required parts fail, recommended ones
warn) and, for `osm_full`, by the benchmark's layer 1 (`./bench cases --layer 1`).

## What else the loader writes (not part of the contract)

- `planet` also has `osm_type` (`N`, `W`, `R`) and a btree index on `(osm_type, node_id)` (looking
  up an object by its id).
- `planet_members`: every relation's members in order (`relation_id`, `seq`, `member_type`,
  `member_id`, `role`), indexed on the member; for example to see that a river's relation and its own
  ways both match.
- `spot_loader_notes`: the objects that have no row or another geometry than their type says, with
  the reason: `no geometry` (a relation of relations only, or with all members outside the extract;
  a way whose nodes are missing), `type=... not built: members kept as a collection` (a multipolygon,
  boundary or route whose rings or lines cannot be built, mostly where the extract cuts them).
- `spot_loader`: the stamp (above); `osm2pgsql_properties`: osm2pgsql's own.

`SPOT_LOADER_OTHER_RELATIONS=skip` leaves out the relations of the other types (as the GitHub
importer does; each gets a note), `collection` (default) keeps them.

## Larger inputs (a country)

Up to `LOADER_SLIM_ABOVE_MB` (2,048 MB of input) osm2pgsql keeps the node locations in memory
(fast; the two pinned extracts, 256 MB, take 100 s for osm2pgsql and 242 s in all with the speed
indexes). Above it the loader switches to slim mode (`--slim --drop --cache $LOADER_CACHE_MB`): the
node locations go into temporary tables of the database and are dropped at the end; with
`LOADER_FLAT_NODES=/somewhere/nodes.bin` (on a mounted volume) they go into a file instead, which pays
off from about a third of the planet. Slim mode was measured on the pinned extracts (`LOADER_SLIM=on`:
osm2pgsql 145 s, 288 s in all, the same rows). Germany (about 4.4 GB of `.osm.pbf`, some 17 times the
pinned input) has not been loaded here; scaled from those runs, expect about 1 to 1.5 hours with the
speed indexes, a database of about 40 GB, and the cache (4 GB by default) plus about 2 GB of RAM for
osm2pgsql, with PostgreSQL's `maintenance_work_mem` of 1 GB or more for the index builds. The rows
mean the same at every size; only the time and the space grow.

## Tests

    LOADER_TEST_DB=postgresql://postgres:lodestar@127.0.0.1:55433/postgres \
      uv run --no-project --python 3.13 --with pytest --with psycopg2-binary==2.9.10 \
      python -m pytest -q -p no:cacheprovider stack/loader/tests

(`./bench offline` runs them with the stack's PostGIS when it is up.) On an invented extract
(`tests/data/sample.osm`): every tag kept, every kind present with its geometry, the notes, the
members, the contract's columns and indexes, the stamp, a second load and slim mode give the same
rows, the setting for other relations, a foreign view left alone; `spotdb.py`'s check and diff; and
the query API's whole test suite on the loader's output (its invented features written as an OSM
extract, `QUERY_API_TEST_LOADED_DB`).
