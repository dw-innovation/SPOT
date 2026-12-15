# SPOT end-to-end stack

A local copy of the SPOT backend with frozen OpenStreetMap data, for an end-to-end benchmark
that covers the whole way from a sentence to the features on the map: the LLM, the tag search,
geocoding, the query API and PostGIS. `./bench` (the repository's root) runs it with the official
benchmark and writes the summary; this file is about the parts.

## Layout

The script expects the repositories side by side (override with the variables in `stack.sh`):

```
<root>/kid2-spot-benchmark            this repository (e2e/)
<root>/kid2-spot-osm-query-api        built as spot-lodestar-osmquery
<root>/kid2-spot-central-nlp-api      built as spot-lodestar-nlp
<root>/kid2-spot-osm-tag-search-api   built as spot-lodestar-tagsearch
<root>/SPOT-osm2pgsql-docker          built as spot-lodestar-import-prod; imports osm_prod
<root>/../Spot-Chatbot                the chat API, built as spot-lodestar-chat; its .env gives
                                      LLM_API_KEY, LLM_BASE_URL and LLM_MODEL (read only)
```

## Use

```
e2e/stack.sh up       # builds, starts, and on first use imports the data and fills the indexes
python3 e2e/smoke.py  # one sentence through the one-shot path and the chat path, hop by hop
e2e/stack.sh counts   # rows per database, documents per index
e2e/stack.sh down     # stops everything; the data volumes stay
```

The query API reads `osm_full` (all tags, like production) by default; `LODESTAR_DB=osm_prod e2e/stack.sh up`
points it at the old filtered import (47 keys).
The query API runs with `RESPONSE_AREA=summary` (its answer has the area's bounds, not its outline): the
frontend draws the search area from the outline it sent.

## The benchmark harness

From the root of this repository, with the stack up (Python 3.11+, standard library only):

```
python -m e2e geocode --set harness        # record the area names of a set (Nominatim, once)
python -m e2e run --path both --set harness --db osm_full --runs 1
python -m e2e diff <run A> <run B>         # which hops differ between two runs
```

`run` sends every case of a set (`e2e/cases/<set>.jsonl`, or `--cases <file>`) through the
one-shot path, the chat path or both, the way the frontend does:

- one-shot: NLP `/transform-sentence-to-imr` (the NLP looks up the tags itself) → validate →
  geocode → run; an answer with no nodes (nothing to search) stops after the NLP, as the
  frontend does;
- chat: `/chat` → the frontend's own `chatQueryToSpotQuery` → validate → geocode → run; later
  turns of a dialogue go through the frontend's `syncChatQuery` and, when the chat says
  `changed`, `mergeChatTurn` (`ChatPanel.tsx`): a new area is geocoded again, an unchanged one
  keeps its outline, and `changed: false` keeps the search.

The frontend code is not re-implemented: `e2e/node/bridge.mjs` imports the TypeScript files of
the frontend checkout (`LODESTAR_FRONTEND`, default `../kid2-spot-frontend`, with its
`node_modules`) and runs them in the frontend's Node image (`node:22.21.1`, host network;
`LODESTAR_NODE=/path/to/node` uses a local Node 22 instead).

Geocoding reads recorded Nominatim answers only (the frontend's request: `format=json`,
`polygon_geojson=1`, `accept-language=en`, `addressdetails=1`; the frontend's candidate rules of
`src/lib/geocoding.ts`, mirrored in `e2e/geocode.py`: the outlines in Nominatim's order, a
settlement known only as a point and ranked above them looked up once more by its address, a
trailing country kept; the first candidate wins, as in `NamedArea.tsx`), from
`$LODESTAR_WORK/e2e/geocode/nominatim/`. `geocode` records such second lookups too. A name that was never recorded
stops that case as a `harness_error`, and the run ends with exit code 2 and the list of missing
names; `python -m e2e geocode --from-run <run>` records them (one request per second, IPv4, a
generic User-Agent). A name Nominatim has no area for is the frontend's `noLocations` error: a
pipeline failure at `geocode`.

Output, under `$LODESTAR_WORK/e2e/runs/<run id>/`:

- `rows.jsonl`, one row per case and run (`schema: e2e.row.v1`): `case_id`, `path`,
  `run_index`, `request_id`, `status` (`ok`, `failed`, `harness_error`), `failed_hop`, `error`,
  `seconds`, `final` (the query of the last run and its features without geometries: `osm_ids`,
  `set_name`, `tags`) and `hops`: per hop `hop`, `turn`, `request_id`, `started_at`, `seconds`,
  `status`, `ok`, `error`, `input`, `output`, and for `convert` the tag search calls it made
  (`fetches`). The area outline is not copied into the rows: it appears as
  `{"$geocode": <key>}`, the name of its cache file.
- `meta.json`: the cases, the database and models the containers run with, the commit of every
  checkout, the harness settings.
- `node.log`: what the frontend code wrote to stderr.

A case stops at its first failing hop. The request id goes to every service as `X-Request-ID`,
to the NLP as the user name (`e2e-<id>`, so it is in the NLP's request log) and to the chat as
`X-Spot-User`. Hops wait up to `LODESTAR_HOP_TIMEOUT` seconds (90; the frontend's routes stop
at 60).

The LLM hub caches answers: an identical request gets the stored answer back. The stack turns
that off for both services (`LLM_NO_CACHE=1` for the chat, `LLMHUB_NO_CACHE=1` for the NLP), so
repeated runs measure the model's real variation. The chat's rate limit is off in the stack (`SPOT_RATE_LIMIT=0`). `diff` checks the rest: between two runs only
the LLM hops (`nlp`, `chat`) may answer differently; any other hop that got the same input must
give the same output. One known exception is listed apart: the query API cuts a set at 500
rows without an order, so which rows of a truncated set are kept can change.

## The report

```
python -m e2e report <run> [--vs <run>] [--categories] [--json]   # a run folder or a run id
python -m e2e real --sample 300 [--path both] [--seed 5]          # logged prompts, privately
```

`report` scores every row against its case's gold (the sets' `gold` field and
`e2e/gold/ids.<db>.jsonl`), prints the figures per path, for dev and held-out apart when a run
has both, and writes `report.json` into the run folder (the same file every time for the same
rows). The rules are in `e2e/score.py`'s docstring; in short:

- **pipeline success**: a query case ran its last search, with objects to look for (a search with
  an area but no objects fails at "area but no objects"); a limit case got no search (the chat
  answered with an empty query, or the NLP gave no nodes). A limit case answered with a search
  is a miss ("limit answered with a query", "(noted)" when the chat also listed a limitation).
  A query case answered with an empty query fails at "chat: no query", although the harness
  stops it later, at geocode. Harness errors are counted apart and not scored (except a limit
  case, which is scored on the model's answer). The frontend's own code (convert, sync, merge)
  not answering within the hop timeout is a timeout of the pipeline at that hop, not a harness
  error.
- **IMR match** of the search in effect at the end against `gold.imr`, per field: area (the same
  OSM area in the geocode cache, so "Cologne" = "Köln"; a failed last lookup is not replaced by an
  earlier turn's area), nodes, names (as the official benchmark:
  equal, same bundle in the tag index, or one name's words within the other's), types, tags (the
  bundle's filters), properties (the other filters), cluster (minPoints, maxDistance), edges
  (type, distance in metres, direction of "contains"); "perfect" is all of them. Nodes are paired
  by their filters, never by name, then by id; names, types, tags, properties and cluster are
  checked on the paired nodes, also when the node counts differ. Distances and lengths are read by the query API's
  rules (`e2e/lengths.py`: "1,100 m" is 1100 m); the value of a length key (height, width, ...)
  is a length even without a unit, so "10" equals "10 m".
- **all conditions kept** (CAP-c2): each condition of the gold IMR on its own (the area, each object
  with its bundle, each property filter, each cluster's minPoints and maxDistance, each relation, and each
  part in `gold.limits`, kept when an answer of the case states a limit); the share of query cases that
  keep every one, and the share of all conditions kept; per category too;
- **tag match**: cases where every node has the gold bundle, and the share of gold nodes that
  have it.
- **result**: precision, recall and F1 of the returned OSM ids against the union of the gold ids;
  a failed case and an empty answer to a non-empty gold score 0, an empty answer to an empty gold
  1. A node over the 500-row cut (`gold.over_cut_on`) counts at most 500 ids on both sides; a cut
  the gold does not expect is listed as "unexpected cut".
- **empty results, timeouts** (a hop that timed out, or the query API's 408), **latency** of a
  case (median, p95, share over the frontend's 60 s) and of each call of the frontend's API routes
  (p95, share over 60 s: the 60 s apply to a route call; a chat turn's chat and convert hops are
  one call of `/api/transformSentence`, geocoding is from the cache and left out), the LLM time
  per case and per call (median), and the first failing hop per failure with a short reason.

A run made with `--runs N` gives each figure as the mean of its N runs with the min-max in
brackets. `--vs` adds the second run's column and the change; a change larger than the wider
min-max of the two runs is marked "beyond noise" (one run each: no band). The cases that got
better or worse are listed by id.

`real` sends a seeded sample of distinct logged prompts (default Spot-Chatbot's
`docs/results/prompt_logs/prompts.parquet`, which needs `pyarrow`: `uv run --no-project
--python 3.13 --with pyarrow python -m e2e real ...`; `--prompts` takes a .jsonl or .txt too)
through both paths. Rows go only to `$LODESTAR_WORK/e2e/real/<run id>/` (git-ignored); the
prompts reach the local stack and the LLM hub, nothing else. Area names are never looked up:
an area that is not in the geocode cache ends the case as "area not recorded"; a map-view
query gets a part of Bonn's centre. It prints and keeps (`summary.json`) counts, shares and
seconds only.

## The query API's speed (session 22)

```
e2e/stack.sh migrate [osm_full]                    # the speed indexes (stack/loader/sql/speed.sql, the query API's copy); an import runs it
python -m e2e speed run --name before --area city --runs 2   # the gold's 165 query IMRs through /run-spot-query
python -m e2e speed run --name before --area mid  --runs 1   # the same in one 3,750 km2 box: 5-10x more rows to look at
python -m e2e speed run --name count --area large --runs 2  # one 41,000 km2 box around the Köln extract: counted first (CAP-c3)
python -m e2e speed compare before after --area city          # median, p95, timeouts, speed-up, and whether the ids are equal
```

`run` writes `$LODESTAR_WORK/e2e/speed/<name>.<area>.jsonl` (seconds, status and ids per set per case and run); `compare`
exits 1 when a case has a new timeout or other ids (a set cut at 500 rows is compared by its count: which 500 come back
is arbitrary). Warm cache, one query at a time; a timeout counts as 20 s. Run it before and after a change to the query
API or the indexes, on the same database; session 25 runs it again on the reimport.

## The gold set

`e2e/gold/cases.jsonl` is written by hand: invented sentences (and dialogues) inside the two
extracts, one per line, each with a category, the query the language model should produce (the
chat API's format: entities and properties by name, relations), or `"expect": "limit"` for a
request SPOT cannot answer (the right answer is a clear limit and no search). The categories:
`basic`, `distance_unit` (every way of writing a distance), `spatial_term` ("near", "next to":
the prompt's distance table), `multi_object`, `cluster`, `height_compare`, `colour`, `contains`
(source = the container), `name_diacritics`, `name_nonlatin`, `same_name`, `any_bundle`,
`property`, `area`, `several_areas`, `vague`, `limit`, `dialogue`, `route` (g297 a line known only by its number in `ref`), `road_number` (g298, g299, a road by the number in its `ref`, which the name test reads as a whole token and the gold reads with its own `ref_matches`), `tag_candidates`
(CAP-c1: a word that is not a SPOT descriptor whose right reading is not the tag search's first candidate, or
is, as a check that the chat keeps it; d21 is the dialogue where the chat asks which crossing is meant),
`all_conditions` (CAP-c2: several conditions in one sentence, objects, properties, clusters and relations, and
in g196 and g199 a part SPOT cannot express, `gold.limits`, which the answer must state as a limit,
`name_forms` (CAP-c5: g206-g216, a name by its start or end (`Grundschule*`, `*banka`), by a German spelling
(`Kennedybruecke`, `Jaegerhof`, `Hauptstrasse`), by its other name (`alt_name`) or by its English name when the
`name` is Cyrillic; the gold's own reading of `~` (`e2e/gold.py`, `text_test`) is independent of the query API's,
and `gold build` after it changed four older cases' ids: g094, g096, g098, g105, each gaining the objects whose
other name or spelling matches), `flexible_areas` (CAP-c3, imr.v2: g217-g229, a circle of a radius around an
address, coordinates or a town, a band of a radius along a river (the Erft, the Sieg, the Vardar), several places at
once, and two areas above 5,000 km² that the query API counts first: North Macedonia and the Regierungsbezirk Köln).
`opening_hours`, `wheelchair`, `surface`, `lit` (CAP-c4: g151 and g230-g247, "open now", "open on Sunday at 10:00", a
wheelchair flag, a surface value, lit; g151 was a limit case until CAP-c4, g247 "stay open late" still is). "now" is
the stack's pinned Monday 10:30 (`OPENING_HOURS_NOW`, `LODESTAR_OPENING_NOW`), so the gold ids do not change with
the day; the gold reads the tag with the query API's `spot_open_at` (applied to the database before the reference SQL
runs) and checks sampled ids with its own plain reading (`gold.open_at`).
`shapes` and `alternatives` (CAP-c6, CAP-c7, CAP-c12: g248-g256, streets that cross a river, bridges over a railway, the
corner of two named streets, a cafe between a bank and a pharmacy (two distances), a band along a river, and "A or B"
as one node with an `or` of the names' filters; the gold reads an `intersects` edge as a shared point, `ST_Intersects`).
`terms_*` (CAP-c8 to CAP-c14: g257-g264, the north of a city, parks above 2 ha, a pharmacy north of a station, cafes with
no pharmacy within 200 m, pharmacies that have three or more cafes within 150 m, the 3 biggest parks, the nearest pharmacy to a
station, a bakery between 100 and 300 m from a bank; the gold reads them with its own SQL: `part_window`, `NOT EXISTS`
and counts on the source, `ST_Azimuth` on the sphere, `ST_Area` / `ST_Length` on the sphere, `ORDER BY ... LIMIT n`; the
scorer compares an edge's finer terms, an area's part and a node's size and top).
`several_areas` (g138-g140) were limit cases until CAP-c3; they are searches of several places now. The harness
looks a circle, a band and several places up as the frontend does (`GeocodeCache.resolve`, mirroring
`resolveFlexibleArea` in src/lib/areaResolve.ts: a circle's centre from the coordinates in its name, else Nominatim's
first answer; a band's line from the first answer that is a line; each place as a named area), and the gold reads
them with its own SQL (`gold.flexible_area_sql`: buffers on the sphere, the union of the outlines).

```
python -m e2e geocode --set dev          # (and heldout, dialogues) record the area names first
python -m e2e gold build                 # everything below, both databases
python -m e2e gold build --case g042     # recompute the ids of one case
python -m e2e gold check --db osm_full   # validate, re-check sampled ids, the query API's view
```

`gold build` writes:

- the gold IMR of each case (in the case sets, under `gold.imr`): each name replaced by the
  filters of its bundle in the tag index the stack serves (`LODESTAR_TAG_INDEX`), properties and
  colours as the frontend's `chatQueryToSpotQuery` builds them (colours from the tag search's
  `datasets/colour_bundles.csv`);
- the reference SQL of each case, `e2e/gold/sql/<id>.sql`, written from the gold IMR by
  `e2e/gold.py` and not by the query API, with its own reading of every part (the outline as
  recorded, not simplified; distance on the sphere; "contains" with its direction; heights in
  metres whatever the unit, numbers in values and tags by the query API's rules (a tag `1,000` is
  1000); `***any***` in any case; `;` lists; names matched in any case and
  script; DBSCAN for clusters, each cluster's id carrying its node; two objects of one type are two different objects), so a query
  API bug shows as a difference instead of being copied into the gold;
- the gold ids, `e2e/gold/ids.osm_prod.jsonl` and `ids.osm_full.jsonl`: per case and node the
  OSM ids (`node/1`, `way/2`, `relation/3`; a cluster node lists the members of its clusters,
  `units` counts the clusters), each query run twice (`stable`);
- the sets `e2e/cases/dev.jsonl` and `heldout.jsonl` (70/30 within each category, seed 4),
  `quick.jsonl` (40 dev cases taken in turn from every category) and `dialogues.jsonl` (with
  their split in `split`). The split and the quick set are frozen per case id in
  `e2e/gold/split.jsonl` (written by `gold build`): a new case gets its split there, in id order
  within its category (dev while the category's dev share is below 70 %), without moving any
  other case, and it does not enter the quick set, so earlier runs stay comparable.

Gold ids that are empty on `osm_prod` because the import drops the key (colours, floors,
`outdoor_seating`, `advertising`, lines such as roads) are the right answer there and say so in
the case's `gold.note`; on `osm_full` every query case has ids. One case (`g013`, restaurants in
Cologne) is larger than the query API's 500-row cut on purpose.

Tests (stubbed hops, plus the real frontend code against an invented tag search when Docker
and the node image are there; `jsonschema` only for the check of the gold IMRs against the IMR
schema, skipped without it):

```
uv run --no-project --python 3.13 --with pytest --with jsonschema python -m pytest -q -p no:cacheprovider e2e/tests
```

## The browser smoke run

```
python3 -m e2e browser [--keep] [--headed] [--no-start]
```

The frontend checkout itself, in headless Chromium, against the stack (chat path): `next dev` in
`node:22.21.1` on 127.0.0.1:5814 with the test sign-in (`SPOT_TEST_SIGN_IN=1`, development only),
then a few searches checked the way a user sees them: the area picker and its outline (several
places of one name, "Athens, Greece"), the dots and their colours, the result count and the
500-row warning, the layer kept while zooming within a step, the Google link of a result, a
follow-up turn, an unknown share link and the security headers. Session 36 added the note's model name before sign-in, the line on what SPOT cannot do, the position button, the density layer, the raw-tags export, the reasons of a thumbs-down, Undo counted as a signal and "show me Paris" (the chat's `focus`; the map move itself needs the geocoder and is not run here). Nominatim is answered from the
geocode cache, every other outside request is blocked, and the frontend signs its calls with the
stack's service secret itself (FE1; there is no proxy any more). Needs Python Playwright
with a Chromium (`LODESTAR_CHROMIUM` for a given binary); screenshots and `browser.json` go to
`$LODESTAR_WORK/e2e/browser/<run id>/`. About 3 minutes (the first start of `next dev` compiles),
about 8 chat turns.

## The IMR schema

The query API owns the IMR schema `imr.v2` (`kid2-spot-osm-query-api/app/schemas/imr.v2.json`):
its root is the form `/run-spot-query` takes (the area resolved, at least one node),
`definitions.Draft` the form before the area is resolved (what the NLP API and the frontend's
chat conversion produce, and `/validate-spot-query` takes). The NLP API, the frontend, the chat
API and this benchmark (`e2e/schemas/imr.v2.json`) keep byte-identical copies, each with its own
drift test. `python -m e2e schema` compares all of them with the source at once (exit 1 when one
differs or is missing); `e2e/tests/test_schema.py` checks every gold IMR of the sets against the
draft form, and against the root once an outline or box is filled in.

The query API also owns the test vectors of how numbers and lengths are read
(`app/tests/data/length_vectors.v1.json`: "1,100 m" is 1100 m, "1,5 km" 1500 m, "1.000 m" 1 m).
The NLP API, the frontend and this benchmark (`e2e/tests/data/length_vectors.v1.json`) keep
byte-identical copies and run every vector against their own reader (here `e2e/lengths.py`,
which the scorer uses); `python -m e2e schema` compares these copies too.

All containers (`spot-lodestar-*`) use the host network and listen on 127.0.0.1 only:

| service | port |
|---|---|
| PostGIS (`osm_prod`, `osm_full`; user `postgres`, password `lodestar`) | 55433 |
| Elasticsearch | 9202 (transport 9302) |
| MongoDB (the NLP's request log) | 27018 |
| tag search | 5810 |
| query API (service token on, secret `lodestar-local-only`) | 5811 |
| central NLP | 5812 |
| chat API (`X-API-Key: lodestar-local-only`) | 5813 |

## Data

Two Geofabrik extracts of 25 Nov 2026, pinned in `osm.sha256`: `koeln-regbez-261125.osm.pbf`
(Köln, Bonn, Aachen) and `macedonia-261125.osm.pbf` (names in Cyrillic and Albanian). Put them
in `$LODESTAR_WORK/osm/download/` (download URLs:
`https://download.geofabrik.de/europe/germany/nordrhein-westfalen/koeln-regbez/koeln-regbez-261125.osm.pbf`
and `https://download.geofabrik.de/europe/macedonia/macedonia-261125.osm.pbf`).

- `osm_prod` is imported by the import repository's own image (`SPOT-osm2pgsql-docker`,
  osm2pgsql 2.1.1; `stack.sh import` builds it): its `filter.lua` with its 47-key
  `allowed_tags.txt` (closed ways with area tags as polygons, other ways as lines,
  multipolygon and boundary relations as polygons, route and waterway relations as lines),
  then its `sql/planet.sql`: the `planet` view over `nodes`, `ways` and `relations`, a GIN index
  on `tags` per table besides osm2pgsql's GiST on `geom`, and `ANALYZE`. Production's own view
  and indexes are not in any repository.
- `osm_full`, the database every measurement runs on, is loaded by the benchmark's own loader
  (`stack/loader`, osm2pgsql 2.1.1; its README has the data contract): every tagged node, way and
  relation with all of its tags in one `planet` table (relations of other types than multipolygon,
  boundary, route and waterway as collections of their members), the relation members in
  `planet_members`, then the speed indexes. `stack.sh import` loads it again by itself when the
  loader's files changed (the stamp in its `spot_loader` table); `stack.sh check osm_full` checks the
  contract, `stack.sh dbdiff <a> <b>` compares two databases.

The tag search index is filled from the tag search repository's committed index file
(`LODESTAR_TAG_INDEX`, default `kid2-spot-osm-tag-search-api/datasets/imr-tag-search-indices.jsonl`,
which `app.search_engine.bundle_sheet` makes from its bundle sheet `datasets/SPOT_OSM-tag-bundles.csv`,
a copy of the five used columns of the canonical key table) with its own `app.search_engine.index`;
the colour index from its `datasets/colour_bundles.csv`. The tag search scores with its own defaults
(S1 with the "no match" threshold, the tag list's own scoring); `LODESTAR_SEARCH_NO_MATCH=<score>` sets its
`SEARCH_NO_MATCH` (`stack.sh up` again to apply it).

## The service token and Elasticsearch's login (session 19)

Every service of the stack but its `/health` needs a service token (`e2e/service_auth.py`, the file every service
runs; `python -m e2e schema` fails when a copy differs). The secret is `LODESTAR_SERVICE_SECRET` (default
`lodestar-local-only`); `e2e.net.call` signs calls to the stack's ports by itself (`auth=False` leaves one
unsigned, for the cases that check what a call without a token gets). Make a token by hand: `SERVICE_TOKEN_SECRET=...
python3 e2e/service_auth.py mint --sub monitor --scope monitor --days 90`. Elasticsearch runs with security on
(user `elastic`, password `LODESTAR_ES_PASSWORD`, default `lodestar-local-only`); `stack.sh` and the cases sign in.
