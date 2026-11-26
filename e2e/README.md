# SPOT end-to-end stack

A local copy of the SPOT backend with frozen OpenStreetMap data, for an end-to-end benchmark
that covers the whole way from a sentence to the features on the map: the LLM, the tag search,
geocoding, the query API and PostGIS.

## Layout

The script expects the repositories side by side (override with the variables in `stack.sh`):

```
<root>/kid2-spot                      this repository (e2e/)
<root>/kid2-spot-osm-query-api        built as spot-lodestar-osmquery
<root>/kid2-spot-central-nlp-api      built as spot-lodestar-nlp
<root>/kid2-spot-osm-tag-search-api   built as spot-lodestar-tagsearch
<root>/SPOT-osm2pgsql-docker          its data/filter.lua and allowed_tags.txt import osm_prod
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

`LODESTAR_DB=osm_full e2e/stack.sh up` points the query API at the all-tags database.

## The benchmark harness

From the root of this repository, with the stack up (Python 3.11+, standard library only):

```
python -m e2e geocode --set harness        # record the area names of a set (Nominatim, once)
python -m e2e run --path both --set harness --db osm_prod --runs 1
python -m e2e diff <run A> <run B>         # which hops differ between two runs
```

`run` sends every case of a set (`e2e/cases/<set>.jsonl`, or `--cases <file>`) through the
one-shot path, the chat path or both, the way the frontend does:

- one-shot: NLP `/transform-sentence-to-imr` (the NLP looks up the tags itself) → validate →
  geocode → run;
- chat: `/chat` → the frontend's own `chatQueryToSpotQuery` → validate → geocode → run; later
  turns of a dialogue go through the frontend's `syncChatQuery` and, when the chat says
  `changed`, `mergeChatTurn` (`ChatPanel.tsx`): a new area is geocoded again, an unchanged one
  keeps its outline, and `changed: false` keeps the search.

The frontend code is not re-implemented: `e2e/node/bridge.mjs` imports the TypeScript files of
the frontend checkout (`LODESTAR_FRONTEND`, default `../kid2-spot-frontend`, with its
`node_modules`) and runs them in the frontend's Node image (`node:22.21.1`, host network;
`LODESTAR_NODE=/path/to/node` uses a local Node 22 instead).

Geocoding reads recorded Nominatim answers only (the frontend's request: `format=json`,
`polygon_geojson=1`, `accept-language=en`; the first Polygon or MultiPolygon wins, as in
`NamedArea.tsx`), from `$LODESTAR_WORK/e2e/geocode/nominatim/`. A name that was never recorded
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

## The gold set

`e2e/gold/cases.jsonl` is written by hand: invented sentences (and dialogues) inside the two
extracts, one per line, each with a category, the query the language model should produce (the
chat API's format: entities and properties by name, relations), or `"expect": "limit"` for a
request SPOT cannot answer (the right answer is a clear limit and no search). The categories:
`basic`, `distance_unit` (every way of writing a distance), `spatial_term` ("near", "next to":
the prompt's distance table), `multi_object`, `cluster`, `height_compare`, `colour`, `contains`
(source = the container), `name_diacritics`, `name_nonlatin`, `same_name`, `any_bundle`,
`property`, `area`, `several_areas`, `vague`, `limit`, `dialogue`.

```
python -m e2e geocode --set dev          # (and heldout, dialogues) record the area names first
python -m e2e gold build                 # everything below, both databases
python -m e2e gold build --case g042     # recompute the ids of one case
python -m e2e gold check --db osm_prod   # validate, re-check sampled ids, the query API's view
```

`gold build` writes:

- the gold IMR of each case (in the case sets, under `gold.imr`): each name replaced by the
  filters of its bundle in the tag index the stack serves (`LODESTAR_TAG_INDEX`), properties and
  colours as the frontend's `chatQueryToSpotQuery` builds them (colours from the tag search's
  `datasets/colour_bundles.csv`);
- the reference SQL of each case, `e2e/gold/sql/<id>.sql`, written from the gold IMR by
  `e2e/gold.py` and not by the query API, with its own reading of every part (the outline as
  recorded, not simplified; distance on the sphere; "contains" with its direction; heights in
  metres whatever the unit; `***any***` in any case; `;` lists; names matched in any case and
  script; DBSCAN for clusters; two objects of one type are two different objects), so a query
  API bug shows as a difference instead of being copied into the gold;
- the gold ids, `e2e/gold/ids.osm_prod.jsonl` and `ids.osm_full.jsonl`: per case and node the
  OSM ids (`node/1`, `way/2`, `relation/3`; a cluster node lists the members of its clusters,
  `units` counts the clusters), each query run twice (`stable`);
- the sets `e2e/cases/dev.jsonl` and `heldout.jsonl` (70/30 within each category, seed 4),
  `quick.jsonl` (40 dev cases taken in turn from every category) and `dialogues.jsonl` (with
  their split in `split`).

Gold ids that are empty on `osm_prod` because the import drops the key (colours, floors,
`outdoor_seating`, `advertising`, lines such as roads) are the right answer there and say so in
the case's `gold.note`; on `osm_full` every query case has ids. One case (`g013`, restaurants in
Cologne) is larger than the query API's 500-row cut on purpose.

Tests (stubbed hops, plus the real frontend code against an invented tag search when Docker
and the node image are there):

```
uv run --no-project --python 3.13 --with pytest python -m pytest -q -p no:cacheprovider e2e/tests
```

All containers (`spot-lodestar-*`) use the host network and listen on 127.0.0.1 only:

| service | port |
|---|---|
| PostGIS (`osm_prod`, `osm_full`; user `postgres`, password `lodestar`) | 55433 |
| Elasticsearch | 9202 (transport 9302) |
| MongoDB (the NLP's request log) | 27018 |
| tag search | 5810 |
| query API (JWT on, secret `lodestar-local-only`) | 5811 |
| central NLP | 5812 |
| chat API (`X-API-Key: lodestar-local-only`) | 5813 |

## Data

Two Geofabrik extracts of 25 Nov 2026, pinned in `osm.sha256`: `koeln-regbez-261125.osm.pbf`
(Köln, Bonn, Aachen) and `macedonia-261125.osm.pbf` (names in Cyrillic and Albanian). Put them
in `$LODESTAR_WORK/osm/download/` (download URLs:
`https://download.geofabrik.de/europe/germany/nordrhein-westfalen/koeln-regbez/koeln-regbez-261125.osm.pbf`
and `https://download.geofabrik.de/europe/macedonia/macedonia-261125.osm.pbf`).

- `osm_prod` is imported the way production is documented: `SPOT-osm2pgsql-docker`'s
  `filter.lua` and its 47-key `allowed_tags.txt`, with osm2pgsql 1.11 (the script uses
  `add_row`, which osm2pgsql 2.0 removed). `sql/prod_view.sql` adds the `planet` view over
  `nodes`, `ways` and `relations`. Production's view and indexes are not in any repository;
  this database has only osm2pgsql's default GiST index per table.
- `osm_full` keeps all tags in one `planet` table (`import/spot_full.lua`, osm2pgsql 2.3).

The tag search index is built from a bundle sheet (`LODESTAR_TAG_INDEX`, a JSONL file in the
format of `datasets/imr-tag-search-indices.jsonl`) with the tag search repository's own
`app.search_engine.index`; the colour index from its `datasets/colour_bundles.csv`.
