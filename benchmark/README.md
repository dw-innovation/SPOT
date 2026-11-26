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
