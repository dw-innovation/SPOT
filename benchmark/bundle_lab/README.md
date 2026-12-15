# Bundle lab

Moved here from the chat repository (review split). It reads and writes the chat checkout's `data/work/` (`SPOT_CHATBOT_DIR`, default `../Spot-Chatbot`) and imports its `spot_chat`; run it from the benchmark's root with `PYTHONPATH=<chat checkout>:.`, and its tests with `SERVICE_AUTH=off SPOT_CHATBOT_DIR=<chat checkout> PYTHONPATH=<chat checkout>:. python -m pytest bundle_lab/tests` in the chat's environment (the chat's two requirements files, pytest, httpx, jsonschema). The official benchmark's chat run counts the hub spend with `bundle_lab.hub_usage` from here.

`bundle_lab/` measures changes to SPOT's tag bundle sheet on a local copy of the tag search,
before anything changes in the canonical sheet or the live service. It needs Docker and the
embedding model `sentence-transformers/all-mpnet-base-v2` in the local Hugging Face cache; all
data goes to `data/work/` (git-ignored).

```bash
python -m bundle_lab.lineage                      # which sheet feeds the live tag search (data/work/bundles/lineage.md)
python -m bundle_lab.retrieval make-gold          # the retrieval test's gold phrases, once
python -m bundle_lab.retrieval run data/work/bundles/base.xlsx --name base   # rebuild + hit@1 / hit@5 / MRR
python -m bundle_lab.index serve --name base      # local tag search on http://127.0.0.1:5081/search_osm_tag_v2
python -m bundle_lab.index down                   # stop the lab's containers
```

- `sheet` turns a sheet into the tag search's index rows (the logic of `tags_to_imr.py`). On the
  tag search's patched branch the same conversion is `app.search_engine.bundle_sheet`, with a
  committed copy of this sheet and a drift check; its rows are the same, except that the one
  bundle without an id here (`length`) has one in the copy.
- `index` runs Elasticsearch (`spot-bundles-es`, port 9201) and the tag search API
  (`spot-bundles-tagsearch`, port 5081) in containers built from the tag search's main branch,
  and fills an index from a sheet; embeddings are cached, a rebuild takes about a minute.
- `retrieval` scores phrases against the local index with the tag search's own hybrid query, per
  source (gold-set names, every descriptor; user, wiki, gap and prop phrases later) and per part (dev /
  held-out). The same sheet gives the same figures every time.
- `hub_usage` runs a script (e.g. `evaluate.py`) and counts the LLM hub's tokens and their cost
  at list prices.
- `demand` finds what users ask for: an LLM pass over the (git-ignored) prompt logs extracts the
  object and attribute phrases of every distinct prompt, the local tag search ranks bundles for
  each phrase, a second LLM pass classifies the frequent ones (hit / wrong / missing / attribute /
  not_osm), and the labelled phrases join the retrieval test as source `user` (split 70/30):

  ```bash
  python -m bundle_lab.demand extract     # phrases per prompt, resumable (data/work/session2/)
  python -m bundle_lab.demand search      # count + local tag search
  python -m bundle_lab.demand judge       # classify phrases asked in >= 2 distinct prompts
  python -m bundle_lab.demand write       # data/work/bundles/demand.xlsx + retrieval rows
  ```
- `world` compares the sheet with how the world tags: taginfo counts (popular tags, top keys, every
  sheet tag, value distributions of property candidates), the OSM wiki's deprecated tags and Map
  features, and the iD tagging schema's presets and search terms (English and the logs' main
  languages). Downloads are cached in `data/work/taginfo/` and `data/work/world/`, one request per
  second; iD preset names and terms join the retrieval test as source `wiki`:

  ```bash
  python -m bundle_lab.world fetch          # cached downloads
  python -m bundle_lab.world report         # data/work/bundles/world.xlsx: coverage, uncovered, unused, deprecated, iD terms
  python -m bundle_lab.world wiki-phrases   # retrieval source `wiki` (split 70/30)
  ```
- `imports` lists which keys the database import keeps (`filter.lua`'s `allowed_tags.txt` of
  SPOT-osm2pgsql-docker, cloned to `data/work/src/`) and which bundles can therefore never match:
  `python -m bundle_lab.imports table` writes `data/work/bundles/import_keys.xlsx`;
  `python -m bundle_lab.imports probe --url <query API>` checks each key with one read query (at
  most 1 per second, 300 in total).
- `changes` holds the change list `data/work/bundles/changes.xlsx`: one proposed edit of the
  sheet per row (fix, remove, split, merge, new bundle, descriptor added / removed / moved),
  with its evidence, import and query needs, risk, trial result and an empty `team_decision`
  column; `python -m bundle_lab.changes apply --out <sheet> [--group ...]` applies rows to a
  copy of the base sheet (a row whose `before` is no longer in the sheet stops the run).
- `lint` checks the sheet (format, one descriptor in several bundles, deprecated and unused
  tags, wildcards the query API reads literally, tags the import drops, long lists,
  `area/point` against taginfo, the old enhancer's merge and split ideas) and writes the
  findings to `data/work/bundles/lint.xlsx` and the fixes as change rows; hand-checked fixes
  live in `bundle_lab/lint_fixes.json`:

  ```bash
  python -m bundle_lab.lint report          # findings + the lint rows of changes.xlsx
  python -m bundle_lab.lint measure         # each group of rows on the retrieval test (dev only)
  ```
- `gaps` fills the gaps on top of the lint's fixes: new bundles for tags the world uses and users
  ask for, tags added to bundles that already name the object, descriptors for wrong and missing
  user phrases, and splits of bundles that mixed objects. The hand-checked entries live in
  `bundle_lab/gap_rows.json`; each becomes a change row (G...) with taginfo counts, iD presets,
  user prompt counts and an expected gain (prompt share x world count), ranked by that gain. No
  descriptor may be a held-out test phrase (the tool refuses). The iD search terms of the new tags
  and the missing user phrases join the retrieval test as source `gap`; the user phrases a row
  answers count its bundle as right too ("relabelled" figures):

  ```bash
  python -m bundle_lab.gaps report          # gap rows in changes.xlsx, data/work/bundles/gaps.xlsx, source `gap`
  python -m bundle_lab.gaps measure         # each kind of gap row on the lint candidate (dev only)
  ```
- `properties` proposes property bundles (phone, website, opening hours, wheelchair, fee, access,
  roof shape, surface, operator, speed limit, one-way, elevation, ...) and words for existing
  ones, on top of the lint and gap rows. The hand-checked entries live in
  `bundle_lab/property_rows.json`; each row (P...) gives the value type as the chat reads it, how
  the chat writes it in a query, what the query API cannot do yet (`needs_query`) and the keys
  the import drops (`needs_import`). iD field labels and terms join the retrieval test as source
  `prop`. `import-proposal` ranks the keys the documented import drops by the bundles they
  unblock and their taginfo uses, with the expected growth of the database:

  ```bash
  python -m bundle_lab.properties report            # property rows, data/work/bundles/properties.xlsx, source `prop`
  python -m bundle_lab.properties measure           # each group of property rows on the gap candidate (dev only)
  python -m bundle_lab.properties import-proposal   # data/work/bundles/import_proposal.md
  ```
- `apply` turns the change list into a new sheet in one step: the rows the team marked
  `accept` (default), the rows the trial kept (`--rows keep`) or all rows, optionally only some
  kinds, without the rows that need the import (`--without-import`) or without some ids. A row
  that builds on a row left out stops the run, or is left out and listed with `--skip-stale`:

  ```bash
  python -m bundle_lab.apply --out data/work/bundles/team/accepted.xlsx      # team_decision = accept
  python -m bundle_lab.apply --rows keep --out data/work/bundles/candidates/keep.xlsx
  # the tag list itself (a .csv) and a verdict column of its own (the later judgment's `rejudged`):
  python -m bundle_lab.apply --rows keep --verdict-column rejudged --changes <changes.xlsx> \
      --sheet ../lodestar/kid2-spot-osm-tag-search-api/datasets/SPOT_OSM-tag-bundles.csv --out list.xlsx
  # then, in the tag search: python -m app.search_engine.bundle_sheet --from-xlsx list.xlsx
  ```
- `trial` measures the whole list on the retrieval test, dev and held-out, strict and
  relabelled: each kind alone and left out, all rows, all without the import-blocked rows, and
  each suspect row left out alone; it writes a keep / drop verdict per row (`trial_verdict`,
  from the dev part only), the kept candidate and `data/work/bundles/trial.xlsx`. Split rows are
  judged on the official benchmark (`splits` compares their gold sentences across runs):

  ```bash
  python -m bundle_lab.trial measure        # runs and leave-one-out (resumable, data/work/session7/)
  python -m bundle_lab.trial verdicts       # trial_verdict, candidates/trial_keep.xlsx, trial.xlsx
  python -m bundle_lab.trial splits cand_*_eval.xlsx --vs base_*_eval.xlsx
  ```

- `search_exp` tries the search side on the same test, with the kept candidate sheet: the score
  fusion (the live query adds a raw BM25 score to a cosine score; here BM25 and the embedding
  ranks are fetched apart and fused on the client: normalised, RRF, kNN only, BM25 only, ...),
  two multilingual embedding models with the same 768 dimensions
  (`paraphrase-multilingual-mpnet-base-v2`, `multilingual-e5-base`, downloaded to the Hugging
  Face cache) on non-English sources (`user_ml`: original words of the prompts, `wiki_ml`: iD
  names in 7 languages; in `retrieval/testset_ml.jsonl`), and one vector per bundle instead of
  per descriptor. `tagsearch_fusion.py` is a drop-in `search_ops.py` for the tag search API with
  the proposed fusion (`index serve --search-ops ... --env FUSION=norm`):

  ```bash
  python -m bundle_lab.search_exp ml-phrases     # the non-English sources, once
  python -m bundle_lab.search_exp run            # every model x unit x fusion (data/work/session8/)
  python -m bundle_lab.search_exp report         # search_exp.xlsx + the team's search_proposals.md
  python -m bundle_lab.search_exp check-api --fusion norm --weight 0.2 --unit bundle   # patched API = emulation?
  ```
- `tagsearch_tune` measures the tag search's scoring on the tag list itself (the tag list's own scoring):
  today's query against S1 (normalised fusion per bundle) at several weights, three analyzer
  variants, two models (S2), with the scores kept, and picks a "no match" threshold on S1's
  0-1 scale: the highest that keeps every descriptor's own bundle and 99% of the right first
  answers of the dev part, against the "no match" phrases (the logs' `not_osm` phrases and invented
  words, `retrieval/negatives.jsonl`). `api` scores a running tag search on the same phrases:

  ```bash
  python -m bundle_lab.tagsearch_tune negatives     # once
  python -m bundle_lab.tagsearch_tune run           # every variant (data/work/session26/tune_list.json)
  python -m bundle_lab.tagsearch_tune calibrate     # the threshold per variant
  python -m bundle_lab.tagsearch_tune api --url http://127.0.0.1:5810/search_osm_tag_v2 --name s26_norm
  ```
- `team` writes the package for the team to `data/work/bundles/team/`: the change list with an
  empty `team_decision` and the sheets "How to decide", "summary", "drops" and "depends_on", the
  candidate sheet, the import and search proposals, the trial's figures and a one-page README on
  applying accepted rows and rebuilding the index: `python -m bundle_lab.team`.

To run the chat or the benchmark against a local index, set
`SPOT_TAG_SEARCH_URL=http://127.0.0.1:5081/search_osm_tag_v2` and `SPOT_BUNDLES_PATH` to the same
sheet.
