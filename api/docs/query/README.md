<img width="1280" height="200" alt="Github-Banner_spot" src="https://github.com/user-attachments/assets/bec5a984-2f1f-44e7-b50d-cc6354d823cd" />

# 🗄️ SPOT OSM Query API

This repository contains the **geospatial query engine** of the SPOT system.  
It receives structured YAML queries and executes them against a **PostGIS database** containing OpenStreetMap (OSM) data.

---

## 🚀 Quickstart


Build the docker container:

```bash
cp .env.example .env
docker build . -t osmapi
```

Run the API using Docker:

```bash
docker run -p 5000:5000 \
  -e DATABASE_NAME='osmgermany' \
  -e DATABASE_USER='postgres' \
  -e DATABASE_PASSWORD='postgres' \
  -e DATABASE_HOST='host.docker.internal' \
  -e DATABASE_PORT='5432' \
  -e TABLE_VIEW='germany' \
  -e SERVICE_TOKEN_SECRET='a-secret-of-16-or-more-characters' \
  -e TIMEOUT='20000' \
  osmapi
```

---

## ⚙️ Environment Variables

| Variable | Description |
|----------|-------------|
| `DATABASE_NAME` | Name of the PostGIS database containing OSM data. |
| `TABLE_VIEW` | View or table within the DB to query from. |
| `DATABASE_USER` | Username for the DB connection. |
| `DATABASE_PASSWORD` | **Secret**: Password for the DB. |
| `DATABASE_HOST` | Host address of the DB server. |
| `DATABASE_PORT` | Port for the DB connection. |
| `SERVICE_TOKEN_SECRET` | **Secret**, 16 characters or more, shared by the SPOT services (`JWT_SECRET` is read when this is unset). Every route but `/health` needs `Authorization: Bearer <service token>` signed with it (HS256, claims `iss` `spot`, `sub`, `scope`, `exp`; `app/service_auth.py`); the service does not start without it. `python app/service_auth.py mint --sub monitor --scope monitor --days 90` makes a read-only token for a monitor. |
| `PORT` | Not read: the image listens on port 5000 (`app/gunicorn.conf.py`); map it with `docker run -p`. |
| `SPOT_QUERY_ASSETS` | The folder with `schemas/` and `sql/` (the IMR schema and the opening hours function). Default: `api/data/query/`; the image copies them to `/app/query` and sets it. |
| `MAX_AREA` | Largest search area in km² that is searched without counting first (default: `5000`); measured on the spheroid, on the outline made valid (a bow-tie is not smaller than its two halves), for `/run-spot-query` and `/get-pg-query`. An outline that is not a Polygon or MultiPolygon is a 422 `areaInvalid`. |
| `AREA_COUNT` | `on` (default): an area larger than `MAX_AREA` is searched when every node has at most `AREA_COUNT_LIMIT` objects in it (counted first); else the 422 `areaExceedsLimit` with `counts`, `detail` and `areaKm2`. `off`: the fixed cap of before. |
| `AREA_COUNT_LIMIT` | Objects per node an area larger than `MAX_AREA` may hold (default: `10000`); each count stops one above it. |
| `AREA_COUNT_TIMEOUT` | Milliseconds the counts of one search may take together (default: `5000`); a count that takes longer refuses the area (`areaExceedsLimit`). |
| `MAX_AREA_COUNTED` | km² beyond which nothing is counted and the area is refused (default: `0`, no such limit). |
| `TIMEOUT` | **Required.** Statement timeout of a query in ms (the code's fallback is `20000`). |
| `SERVICE_AUTH` | `on` (default) or `off`: **no authentication**, local development only. `AUTH_ENABLED=false` is read as `off` (the old setting, which defaulted to `false`). |
| `ENVIRONMENT` | `development` adds the generated SQL to each answer (default: `production`). |
| `DATABASE_POOL_MAX` | Most connections the pool holds (default: `20`; the old service had 2 workers with 10 each; a junk value stops the start). |
| `DATABASE_CONNECT_TIMEOUT` | Seconds a database connection attempt may take (default: `10`). |
| `HEALTH_TIMEOUT_SECONDS` | Statement timeout of the `/health` check (default: `5`). |
| `MAX_NODES_PER_SET` | Maximum number of result nodes returned per set/subquery; exceeding sets are truncated and flagged with a warning (default: `500`). |
| `RESPONSE_AREA` | `full` (default): `/run-spot-query` echoes the area with its outline, which the frontend draws; `summary`: only its type, name, centre and bounds. The newer frontend draws its own outline and works with either; the frontend of `main` needs `full`. The local stack runs `summary`. |
| `TAG_TOKENS` | `auto` (default), `on` or `off`: answer `=` on an ordinary key from the GIN index on `spot_tag_tokens(tags)` that `sql/speed.sql` of the import repository (`SPOT-osm2pgsql-docker`) creates. `auto` uses it when every table the view reads has that index and the index carries the stamp of `spot_tag_tokens()`'s current source (checked in the database, see `SPEED_CHECK_SECONDS`; an index built by another version of the function would miss rows, so it is not used, with a warning, until `speed.sql` has rebuilt it), `on` always (trust the migration), `off` never. The same rows come back either way; see "Speed". |
| `NAME_MATCH` | `auto` (default), `wide` or `plain` (wider name matching). A `~` test on `name` also reads `alt_name`, `official_name`, `short_name`, `old_name`, `int_name`, `loc_name` and every `name:<language>` from `spot_name_text(tags)`, the trigram index `sql/speed.sql` of the import repository makes; `auto` does it when every table the view reads has that index with the function's current stamp (checked like `TAG_TOKENS`, see `SPEED_CHECK_SECONDS`), `wide` always, `plain` never. Whatever the index, a `*` at the end of the value (`Ma*`) means starts with, at the start (`*bahnhof`) ends with, and the German spellings ae/ä, oe/ö, ue/ü and ss/ß are one name (`Kennedybruecke` finds `Kennedybrücke`), except in `plain`, which is the test as before the other names were read (the key alone, the value as written). A value with a digit (`A 555`, `L124`, `66`) also matches a road or line number in `ref`, `int_ref`, `nat_ref`, `reg_ref` or `official_ref` as a whole item of a `;` list, spaces, hyphens and case ignored (`106` never finds `1067`), from `spot_ref_tokens(tags)` and its GIN index (same file, same stamp check, same setting; not read without the index or in `plain`). |
| `OPENING_HOURS` | `auto` (default) or `off` (opening hours). A condition `opening_hours = "open now"` (also `open 14:30`, `open sunday`, `open friday 22:00`; the day names are English, full or short) is read by the SQL function `spot_open_at` of `sql/opening_hours.sql`: `24/7`, day lists and ranges, several time ranges, `off`, hours past midnight, later rules replacing earlier ones; public holidays are not known and a value in another form (a comment, `sunrise`, months, `+`) is never open. `auto` installs the function the first time a search needs it and the database lacks it, when the role may create it; `off` never does (the search then answers 400 `openingHoursUnavailable`). A read-only role needs `psql -f sql/opening_hours.sql` once. Any other value of `opening_hours` (`24/7`, `***any***`) is the plain test as before. |
| `OPENING_HOURS_TIMEZONE` | The zone "open now" is read in (default `Europe/Berlin`; the zone of an object is not in the data). |
| `OPENING_HOURS_NOW` | A local time (ISO, e.g. `2026-11-30T10:30:00`) that "open now" means instead of the clock: for tests and the benchmark stack only. |
| `SPEED_CHECK_SECONDS` | How long the `auto` check of `TAG_TOKENS` is remembered (default: `30`), so a migration or an import is noticed without a restart. |
| `TEMP_TABLES` | `on` (default) or `off`: the objects of a node that takes part in a relation go into an indexed temporary table before the relations are joined. The same rows come back either way; see "Speed". On a read replica (`pg_is_in_recovery()`) or for a role without the `TEMP` privilege this is checked (remembered like the token index) and the single query is used; a `CREATE TEMP TABLE` that is refused anyway is run again once as the single query, never a 500. |
| `TEMP_BUFFERS` | PostgreSQL's `temp_buffers` of each pooled connection, memory the temporary tables may use before they spill to disk (default: `128MB`; used only as far as needed). It is per connection: with the pool of 10, up to 1.3 GB can be claimed by a busy service, so lower it where memory is short. |

> **🔒 Security Note:** Store sensitive information in a `.env` file. Never commit secrets to version control.

---

## 🔑 Features

- Parses structured SPOT YAML and executes geospatial queries
- Uses spatial indexing via **PostGIS**
- Returns precise geographic object matches (with metadata & geometry)
- Supports query filtering based on entities, properties, and spatial relationships

---

## 🔌 API Endpoints

### POST `/validate-spot-query`

Checks a query in its draft form (the area may still be a name): the schema, then the checks the
builder needs. 200 `{"status": "success"}` or a 400 that says what is wrong.

### POST `/run-spot-query`

Runs a query whose area is resolved (an outline, or the map view's box) and answers the matching
objects as a GeoJSON FeatureCollection, with `sets` (names and counts per set), `area`, `timing`
and, when a set was cut at `MAX_NODES_PER_SET`, `warnings` (`maxNodesExceeded`).

### POST `/get-pg-query`

The SQL `/run-spot-query` would run for the query, as text (for debugging).

### GET `/health`

200 while the database answers, 503 otherwise; no token needed.

### The IMR schema

`app/schemas/imr.v2.json` is the contract for the queries this API takes (JSON Schema, draft 07),
in two forms:

- the schema's root: what `/run-spot-query` and `/get-pg-query` accept. The area is resolved: a
  GeoJSON `geometry` for `type: area`, the `bbox` (4 numbers) for `type: bbox`, the `center`
  ([lon, lat]) for `type: circle`, the line's `geometry` for `type: along`, every part resolved
  for `type: areas`;
- `definitions.Draft`: what `/validate-spot-query` accepts, the form the NLP API and the
  frontend's chat conversion produce before the frontend resolves the area (an area, a circle's
  place or a line by name, a bbox area without its box, no nodes for an answer with nothing to
  search).

The kinds of area (v2 added the last three; `app/lib/area_kinds.py`):

| `type` | what is searched | resolved by |
|---|---|---|
| `area` | the outline (`geometry`, Polygon or MultiPolygon), simplified by 0.001° | `geometry` |
| `bbox` | the box (`bbox`), two boxes across the date line | `bbox` |
| `circle` | everything within `radius` (a length: `"2 km"`) of `center` ([lon, lat]), on the spheroid | `center` |
| `along` | everything within `radius` of `geometry` (a road or a river as a line; any geometry) | `geometry` |
| `areas` | any of 2 to 10 areas (`areas`, each of type area, circle or along) | every part |

`value` names the place, the line or the area as the user wrote it. An object is found when it
touches the area (`ST_Intersects`). The answer's `area` echoes, for a circle, a band and several
areas, the `outline` the search tested (GeoJSON text) and the `area_km2`. A radius that is not a
length above 0 is a 400 `invalidRadius`; an area by name without its centre, line or outline a 400
`areaNotResolved`.

**v1 to v2.** Every v1 document is a v2 document as it is (the 165 gold IMRs are checked in
`tests/test_areas_cap_c3.py`): nothing stored needs rewriting. A reader that still holds the v1
copy cannot read the three new kinds, which is why the version changed.

Fields the services add for display (`display_name` on nodes, `spatial_term` on edges) are part of
the schema; other extra fields are allowed and ignored. The NLP API, the frontend, the chat API and
the end-to-end benchmark keep byte-identical copies with a drift check, so change the file here
first and copy it on. A change that rejects what the previous version accepted, or that a reader of
the previous version cannot read, gets a new version (`$id` and file name).

**Large areas.** An area up to `MAX_AREA` (5,000 km²) is searched as it is. A larger one is counted
first (`AREA_COUNT`): every node's objects in the area, each count stopping at `AREA_COUNT_LIMIT` +
1 (10,000), all within `AREA_COUNT_TIMEOUT` (5 s). When no node has more, the search runs at any
size (a rare object in a whole country); otherwise the 422 `areaExceedsLimit` says how many there
are (`counts`, `detail`), so the user can name a smaller area. A search that ran after counting says so in
its answer: `counted` with `areaKm2` and the `counts` per node.

### Distances

A relation's `value` and a cluster's `maxDistance` are read by one parser (`parse_length` in
`app/lib/utils.py`): the whole value must be a number and, optionally, a unit; no unit is metres.

- Units, in any case: m, metre(s), meter(s), km, kilometre(s), kilometer(s), cm, mm, ft, foot,
  feet, `'`, in, inch(es), `"`, yd, yard(s), mi, mile(s), nmi.
- Numbers: `1.5` and `1,5` are 1.5; `1,100` and `1,000,000` have thousands separators (a comma
  followed by groups of three digits, unless the number starts with `0,`); with both marks the
  last one is the decimal mark (`1.000,5`, `1,000.5`); a single `.` is always a decimal point.
- Feet and inches: `6'5"`.
- The rules are shared as test vectors, `app/tests/data/length_vectors.v1.json`: the NLP, the
  frontend and the end-to-end benchmark keep byte-identical copies and test their own readers
  with them. A change to the rules changes this file; copy it to the others.
- Refused with `invalidDistance` and the reason: a travel time (`5 minutes`, `10 min walk`), a
  negative distance, a unit this API does not know, words around the number (`about 200 m`).

### Tag values

- `***any***` (in any case, `***ANY***` too) tests only that the key is present, whatever the
  key (also height, width, length).
- Length keys (`height`, `width`, `length`, `min_height`, `roof:height`, `est_height`, `ele`):
  the value is a length (read as above, negative allowed) and the tag's value is read in metres
  too (a number with or without `m`, or with `km`, `ft`/`'`, or feet and inches like `8'6"`;
  anything else never matches). The tag's number is read by the same rules as a value, so a tag
  `1,000` is 1000 and `1,5` is 1.5. `=` and `~` match when the two differ by less than a
  millimetre, so `height = 10` finds the tags `10`, `10 m` and `32.8084 ft`; `<` and `>`
  compare the lengths.
- `<` and `>` on any other key compare plain numbers (`-1`, `2,5`, `1,000`, in the value and in
  the tag); a value with a unit
  (`population > 1m`) is refused with `invalidNumber`, a tag that is not a plain number never
  matches.
- Otherwise `=` compares the text in any case and also matches one value of a `;` list
  (`cuisine=pizza` finds `italian;pizza`); `~` means "contains", in any case, comparing only
  letters and digits, of any script (`Café` is not `Cafe`, `Кафе` finds `Кафе Москва`, `St
  Peter` finds `St. Peter`). Letters outside A–Z need the database's character type to be a
  UTF-8 locale (as in the PostGIS images), not `C`.

### Relations, clusters and areas

- `distance`: the shortest distance between the two objects' geometries, in metres in the UTM
  zone of the area's centre.
- `contains`: the source contains the target, its outline included (`ST_Covers`); the direction
  counts.
- `intersects`: the two objects meet or cross, share at least one point (`ST_Intersects`): a street and
  the river it crosses, two streets at a corner, a bridge over a river. No direction.
- Finer terms (all optional, an edge that has one keeps its direction, the source is what the result is about):
  `direction` on a distance edge (eight compass words: the source lies within 45 degrees of that direction of the
  target, centroids, grid north of the UTM zone), `min_value` (at least that far apart), `negate` (no object of the
  target in the relation: "no pharmacy within 300 m"; the target is then no result), `min_count` / `max_count` (at
  least / at most so many of the target; "at most" includes none). On a node: `size` (`min_area`, `max_area` as
  `1 ha`, `5000 m2`, `2 km2` for polygons, `min_length`, `max_length` for lines) and `top` (`n` up to 100, `by`
  `area`, `length` or `distance` to the node `to`, `order`): only the n biggest, longest or nearest of that set, after
  its relations. On the area: `part` (`north` ... `northwest`, `center`) cuts a named area's outline to a half, a
  quarter or its middle third before the search. Errors: `invalidEdge`, `invalidSize`, `invalidTop`, `invalidAreaPart`.
- A cluster is one feature per DBSCAN group, whatever tags its members have: the centre of its
  members, their ids in a fixed order, and the tags all members share.
- The area: an outline (a GeoJSON geometry; a Feature or FeatureCollection is unwrapped) or a
  box `[min lon, min lat, max lon, max lat]`, also across the date line (longitudes beyond ±180
  are wrapped). Objects count when their geometry intersects it. Its size, checked against
  `MAX_AREA`, is measured on the spheroid.

### Speed

The same search gives the same rows with every setting below; only the time differs
(`app/tests/test_speed_cap_speed.py` runs the searches with the settings on and off and compares the ids).

- **`=` from an index** (`TAG_TOKENS`). `=` on an ordinary key is case-insensitive and matches one value
  of a `;` list, so a plain jsonb containment would miss `cuisine=Italian` and `italian;pizza`.
  `sql/speed.sql` of the import repository (`SPOT-osm2pgsql-docker`; a copy in `app/tests/data/`)
  creates `spot_tag_tokens(tags)`, every tag as lower-case `key<chr(1)>value` plus each item of a `;`
  list, and a GIN index on it per table; `=` becomes `spot_tag_tokens(tags) @> ARRAY[...]`. `***any***`
  (`tags ? key`) keeps the GIN index on `tags` of the import. `auto` looks in the database whether every
  table the view reads has the index, so the service can be deployed before or after the migration and
  survives a reimport (a reimport without `sql/speed.sql` falls back to the plain test).
- **`~` from a trigram index.** The contains test is `lower(regexp_replace(tags->>key, '[^[:alnum:]]', '',
  'g')) LIKE '%text%'`, the expression the pg_trgm indexes of `sql/speed.sql` cover (keys `name`, `brand`,
  `short_name`, `name:en`, `int_name`, `official_name`, `addr:street`; another key is a scan, as before).
  A text shorter than three characters cannot use a trigram index.
- **Temporary tables** (`TEMP_TABLES`). A node that takes part in a relation is selected once into a
  temporary table with a GiST index on the geometry its relations read, and `ANALYZE`d, before the
  relations are joined, all in one transaction under one `TIMEOUT` (each statement gets what is left).
  `/get-pg-query` still returns the single query without them.
- **The cut is made in each set's branch** (`LIMIT MAX_NODES_PER_SET + 1`), not by numbering every row
  afterwards; which rows a cut set keeps was arbitrary and is.
- **The search outline is simplified once** per request (in the size check) and sent as a constant.

### Errors

Every answer is JSON. A failure has `{"status": "error", "errorType", "message"}`:

| Status | `errorType` | When |
|--------|-------------|------|
| 400 | `spot_queryInvalid` | The query does not fit the schema (`schemaInvalid: <reason> (at <place>)`), its area was never looked up (`areaNotResolved: ...`: an area by name without its outline, a map view without its box), or a check after it fails: duplicate node names or ids, a broken edge, a node without filters, or a value the query cannot convert. The message starts with a code, e.g. `duplicateNodeNames` or `invalidDistance: '5 minutes' is a travel time; SPOT searches by distance (m, km, ft, mi) (the distance between 'cafe' and 'pharmacy')`. `/validate-spot-query` runs the same checks, so what validates also builds. |
| 422 | `areaInvalid` | The area cannot be read, or is larger than `MAX_AREA` and holds more than `AREA_COUNT_LIMIT` objects of a node (message `areaExceedsLimit`, with `detail`, `counts` and `areaKm2` when it was counted). |
| 504 | `queryTimeout` | The query ran longer than `TIMEOUT` ms (it was a 408 before). |
| 400, 404, 405, 415 | `badRequest`, `notFound`, `methodNotAllowed`, `unsupportedMediaType` | A body that is not valid JSON (400), an unknown route, a wrong method, a body whose `Content-Type` is not `application/json` (415). |
| 401 | `unauthenticated` | No valid service token (missing, expired, wrong signature or scope). `/health` needs none. |
| 503 | `databaseUnavailable` | The database cannot be reached or went away (a refused connection, a pool with no live connection); try again shortly. A dead pooled connection is replaced and the replacement is checked first. It was a 500, which looked like a bug of this API. |
| 500 | `databaseError` | The database refused a query; the answer says no more (the text of a PostgreSQL error holds SQL and names), the error is logged. |
| 500 | `internalError` | A bug: the traceback is logged, the answer says no more. |

### Tests

From `app/` (the pinned `psycopg2` needs `pg_config` to build; `psycopg2-binary` of the same
version works for the tests):

```bash
pip install -r requirements.txt pytest
python -m pytest tests
```

Without a database this runs the schema, the checks and the error answers; the tests that run
queries are skipped. They need a PostGIS server where they may create a database: each run
creates `spot_qa_test_<random>`, fills a `planet` table with a few invented features
(`tests/pg_fixture.py`) and drops it at the end.

```bash
URL=$(scripts/test-db.sh up)          # a throw-away PostGIS in Docker, data in memory
QUERY_API_TEST_DB=$URL python -m pytest tests
scripts/test-db.sh down
```

`QUERY_API_TEST_DB` may also point at any other PostGIS server (a libpq URL to its `postgres`
database). The DB-backed tests include the end-to-end benchmark's 165 gold IMRs
(`tests/data/gold_imrs.jsonl`): each must validate, build and run.

### Authentication

With `AUTH_ENABLED=true`, every route but `/health` requires a JWT (HS256, signed with `JWT_SECRET`) in the `Authorization` header of each request (by default authentication is off, see `AUTH_ENABLED` above):

`Authorization: Bearer <your_jwt_token>`

---

## 🛠️ Architecture & Workflow

For a visual representation of how the service functions, please refer to the architectural diagram:

![workflow OT++ query service](https://github.com/dw-innovation/kid2-ot-osm-api/assets/6747121/ad5fef02-6e6c-4a0d-97c4-03dfde833122)

---

## 🧩 Part of the SPOT System

This module is typically called by:
- [`central-nlp-api`](https://github.com/dw-innovation/kid2-spot-central-nlp-api) — which translates natural language into SPOT YAML and handles orchestration
- [`frontend`](https://github.com/dw-innovation/kid2-spot-frontend) — to display query results on a map

---

## 🔗 Related Docs

- [Main SPOT Repo](https://github.com/dw-innovation/kid2-spot)
- [Central NLP API](https://github.com/dw-innovation/kid2-spot-central-nlp-api)
- [Frontend UI](https://github.com/dw-innovation/kid2-spot-frontend)

---

## 🙌 Contributing

We welcome contributions of all kinds — from developers, journalists, mappers, and more!  
See [CONTRIBUTING.md](https://github.com/dw-innovation/kid2-spot/blob/main/CONTRIBUTING.md) for how to get started.
Also see our [Code of Conduct](https://github.com/dw-innovation/kid2-spot/blob/main/CODE_OF_CONDUCT.md).

---

## 📜 License

Licensed under [AGPLv3](../LICENSE).
