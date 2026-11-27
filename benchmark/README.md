# kid2-spot-benchmark

The benchmark of SPOT in one place and behind one command: the end-to-end benchmark (a sentence
through the whole pipeline to the features on the map, on a local copy of every service with frozen
OpenStreetMap data) and the official benchmark (the language model's structured query against the
282 annotated gold sentences). Both moved here with their history: `e2e/` from `kid2-spot`,
`benchmarking/` from `kid2-spot-datageneration` (which is legacy now).

```
./bench quick                  # starts the stack, the quick set on both paths (1 run), prints the summary
./bench full                   # dev, held-out and dialogues (3 runs each), the official benchmark (3 runs, both paths)
./bench full --real            # ... and 300 logged prompts (private: counts and seconds only)
./bench offline                # no LLM hub, free: the tests of every layer's code and the contract copies
./bench compare <run> <run>    # two bench runs side by side (or two e2e runs: the harness's own --vs report)
./bench summary <run>          # write and print a run's summary again
./bench baseline <run>         # make a run the baseline the others are compared with (baseline.json)
./bench stack up|down|status|counts [--db osm_full|osm_prod]
```

`./bench quick` and `./bench full` take `--name <run>` (default: the time), `--db` (default
`osm_full`, all tags, like production) and `--runs`; a step whose output exists is skipped, so the
same command carries on after an interruption. The stack stays up afterwards (`./bench stack down`).

## Layout

The repositories sit side by side (`LODESTAR_ROOT`, default: this repository's parent folder):

```
<root>/kid2-spot-benchmark            this repository
<root>/kid2-spot-osm-query-api        built into the stack; owns the IMR schema and the length vectors
<root>/kid2-spot-central-nlp-api      built into the stack; its prompt and parser for the one-shot official runs
<root>/kid2-spot-osm-tag-search-api   built into the stack; its committed index file fills Elasticsearch
<root>/kid2-spot-frontend             its own conversion code runs in the chat path (Node 22 in Docker)
<root>/SPOT-osm2pgsql-docker          imports osm_prod
<root>/../Spot-Chatbot                the chat API (built into the stack, runs the chat's official
                                      predictions); its .env gives LLM_API_KEY, LLM_BASE_URL, LLM_MODEL
```

Data, downloads and outputs go to `LODESTAR_WORK` (default `../Spot-Chatbot/data/work`, never
tracked): the extracts under `osm/download/`, the recorded geocoding under `e2e/geocode/`, the e2e
runs under `e2e/runs/<run>/`, the bench runs under `bench/<run>/`. The official gold sheet and the
bundle sheet are not in any repository: `BENCH_GOLD` (default
`../Spot-Chatbot/data/goldstandard_testing_dataset.xlsx`, sheet `BENCH_GOLD_SHEET`,
`descriptor_updates_13052026`) and `BENCH_KEY_TABLE` (default `../Spot-Chatbot/data/SPOT_OSM-tag-bundles.xlsx`).
The other settings are in `spotbench/config.py`.

Needs: Docker, Python 3.11+ on the host (the harness uses the standard library only), `uv` (it
builds the scorer's environment from `benchmarking/requirements.txt` and the chat's from its
requirements).

## What a run gives

A bench run is a folder `bench/<run>/` under `LODESTAR_WORK`:

- `summary.md` (also printed): one page. ✅/⚠️/❌ per layer, the headline figures against the
  baseline with the noise band (the lowest to the highest of the runs; ❌ = a pipeline success or
  result F1 that fell beyond it, ⚠️ = a fall with one run on each side, timeouts or harness errors),
  the failing cases with the hop where they broke and a one-line reason, and the cases worse than
  the baseline.
- `tables.md`: the details, by kind of question (plain objects, distances, heights and measurements,
  colours, names in Latin and non-Latin script, contains, clusters, properties, areas, vague
  wording, limit cases, dialogues: success, F1 and cases better / worse, both paths side by side), by
  the hop where it broke (LLM, tag search, the frontend's conversion code, schema validate, geocode,
  query API; and for cases that ran, whether the IMR or only the ids differ), by area and script
  (the Köln region vs North Macedonia, Latin vs Cyrillic), the official benchmark by part of the
  query (areas, entities, properties, relations, spatial terms; dev / held-out / all), and one row per
  failing case (sentence, expected, got).
- `failures.jsonl`: the failing cases with the gold IMR and the IMR the pipeline produced.
- `bench.json`: what ran (the e2e run ids, the official files, the spend of the official runs).

The layers, each pointing at the part that broke:

| layer | what | where |
|---|---|---|
| 1 data | import row counts, sampled rows against the extracts | session 18e |
| 2 tag list | every bundle findable, ids equal to the one list, index not stale | session 18e |
| 3 query model | the official benchmark, sentence → query, both paths | `benchmarking/`, `spotbench/official.py` |
| 4 services | each service alone; today the copies of the IMR schema and the length vectors | `python -m e2e schema`; session 18e |
| 5 end to end | both paths, sentence → map features on the small extracts | `e2e/` |
| 6 dialogues | multi-turn chats to the final map | `e2e/` (set `dialogues`) |
| 7 real prompts | logged prompts, privately (optional) | `python -m e2e real` |

The baseline is `baseline.json` (a bench run's name and its e2e runs and official files under
`LODESTAR_WORK`). A quick run is compared with the baseline's dev run restricted to the quick
cases (the quick set is a part of dev). Runs on another database than the baseline's are shown
without a baseline.

## The end-to-end benchmark

`e2e/README.md`: the local stack (`e2e/stack.sh up|down|status|counts|import|index`), the harness
(`python -m e2e run | report | diff | geocode | gold | schema | real | browser`), the gold set and the
scoring rules. The stack builds every service from its sibling checkout, so the benchmark measures
the code on those branches.

## The official benchmark

`benchmarking/`: the scorer (`python -m benchmarking.evaluate_results --key_table_path <sheet.xlsx>
--gold_file_path <gold.xlsx> --gold_sheet_name <sheet> --pred_file_path <predictions.jsonl>
--out_file_path <x_eval.xlsx> --out_file_path_sum <x_eval-summary.xlsx>`), the production model's
runner (`python -m benchmarking.run_hub_predictions`, the central NLP's prompt on the LLM hub, every
request with a fresh answer; `benchmarking.reask_failed` asks again for rows that failed on the
network), `benchmarking.through_nlp_parser` (the answers as the NLP reads them), and
`benchmarking.report` (the scores per part: dev and held-out, every third gold sentence by the hash
of its text, as the chat repository's `benchmark_report.py`). The chat's predictions come from the
chat repository's `evaluate.py --jsonl`. Objects with the same name or bundle are paired one by one;
a distance is right when both sides are the same length in metres; a term with a compass direction
matches only the same direction; relations the gold does not have count as errors;
`--strict_spatial_terms` lets a wrong or missing spatial term fail the relations. The model's
answers vary by one to two points of perfect match from run to run: compare three runs with three.

## Tests

```
./bench offline                                                        # all of the below, with a summary
uv run --no-project --python 3.13 --with pytest --with jsonschema python -m pytest -q -p no:cacheprovider e2e/tests spotbench/tests
HF_HUB_OFFLINE=1 uv run --no-project --python 3.11 --with pytest==8.0.0 --with-requirements benchmarking/requirements.txt \
  python -m pytest -q -p no:cacheprovider benchmarking/tests                # KEY_TABLE=<sheet.xlsx> for a real key table
```

Some e2e tests need the stack, Docker or the sibling checkouts and are skipped without them; the
scorer's tests load `cross-encoder/nli-deberta-v3-base` (downloaded once into the Hugging Face cache).

This repository has no remote yet: it is local until the team decides where it goes.
