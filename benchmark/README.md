<img width="1280" height="200" alt="Github-Banner_spot" src="https://github.com/user-attachments/assets/bec5a984-2f1f-44e7-b50d-cc6354d823cd" />

# 📏 SPOT Benchmark

This repository holds the **benchmark of the SPOT system**: how well a sentence becomes the right query, and how well
the whole pipeline finds the right places on the map.  
It brings together two benchmarks behind one command, `./bench`:

- the **end-to-end benchmark** (`e2e/`): a sentence goes through a local copy of every SPOT service, on frozen
  OpenStreetMap data, to the features on the map; moved here from the [main SPOT repository](https://github.com/dw-innovation/kid2-spot);
- the **official benchmark** (`benchmarking/`): the language model's structured query against the 282 annotated gold
  sentences; moved here from `kid2-spot-datageneration` (which is legacy now).

The history of both came along. The local checkout keeps the folder name `kid2-spot-benchmark`, which the scripts and
the other SPOT repositories' CI jobs expect next to them.

---

## 🚀 Quickstart

Needs Docker, Python 3.11+ on the host (the harness uses the standard library only) and `uv` (it builds the scorer's and
the chat's environments).

```bash
./bench quick                  # starts the stack, runs the quick set on both paths (1 run), prints the summary
./bench full                   # dev, held-out and dialogues (3 runs each) and the official benchmark (3 runs, both paths)
./bench offline [--stack]      # no LLM hub, free: every layer's tests, the contract copies, layers 1, 2 and 4
                               # (with the stack up; --stack starts it) and every fixed bug's regression case
./bench official [--path oneshot|chat|both] [--runs 3] [--name X] [--nlp DIR]
                               # the official benchmark alone: mean, range, dev, held-out, USD per run
```

`./bench quick` and `./bench full` take `--name <run>` (default: the time), `--db` (default `osm_full`, the whole OSM
data, loaded by `stack/loader`) and `--runs`. A step whose output exists is skipped, so the same command carries on after
an interruption. The stack stays up afterwards (`./bench stack down`).

More commands:

```bash
./bench full --real            # ... and 300 logged prompts (private: counts and seconds only)
./bench ab-export <ref>        # the central NLP's app/ and data/ at a commit (git archive, read-only) for --nlp
./bench offline --repo <repo>  # only one repository's part: its fixes and the contract copies (its CI job)
./bench cases --bug QA1        # some of the checks and regression cases, one line each (--layer, --target, --name; --units adds unit tests)
./bench compare <run> <run>    # two bench runs side by side (or two e2e runs)
./bench summary <run>          # write and print a run's summary again
./bench baseline <run>         # make a run the baseline the others are compared with (baseline.json)
./bench stack up|down|status|counts [--db osm_full|osm_prod]
./bench monitor [--env FILE]   # the monitor and dashboard; --once check|canary|offline|quick|render
```

---

## 📦 Layout

The SPOT repositories sit side by side (`LODESTAR_ROOT`, default: this repository's parent folder):

```
<root>/kid2-spot-benchmark            this repository
<root>/kid2-spot-osm-query-api        built into the stack; owns the IMR schema and the length vectors
<root>/kid2-spot-central-nlp-api      built into the stack; its prompt and parser for the one-shot official runs
<root>/kid2-spot-osm-tag-search-api   built into the stack; its committed index file fills Elasticsearch
<root>/kid2-spot-frontend             its own conversion code runs in the chat path (Node 22 in Docker)
<root>/SPOT-osm2pgsql-docker          the importer of osm_prod (the old 47-key figures only)
<root>/../Spot-Chatbot                the chat API, built into the stack; its .env gives LLM_API_KEY, LLM_BASE_URL, LLM_MODEL
```

Inside this repository:

```
kid2-spot-benchmark/
├── bench                  # the one command
├── spotbench/             # the runner: summary, official runs, regression cases, monitor
│   ├── cases/             # checks of layers 1, 2 and 4 and the fixed bugs' regression cases
│   └── monitor/           # canary, checks, alerts, status page
├── e2e/                   # the end-to-end harness, its case sets and gold data (e2e/README.md)
├── benchmarking/          # the official benchmark: scorer, runners, gold annotations, tests
├── stack/loader/          # loads the whole OSM data (no tag filter) into PostGIS (stack/loader/README.md)
├── monitor/               # Compose file and Dockerfile of the monitor
├── deploy/                # build, test and ship a trimmed copy of the pipeline (deploy/README.md)
├── baseline.json          # the run the others are compared with
└── .github/workflows/     # bench-offline.yml
```

Data, downloads and outputs go to `LODESTAR_WORK` (default `../Spot-Chatbot/data/work`, never tracked): the extracts under
`osm/download/`, the recorded geocoding under `e2e/geocode/`, the e2e runs under `e2e/runs/<run>/`, the bench runs under
`bench/<run>/`. The official gold sheet is in no repository: `BENCH_GOLD` (default
`../Spot-Chatbot/data/goldstandard_testing_dataset.xlsx`, sheet `BENCH_GOLD_SHEET`, `descriptor_updates_13052026`). The key
table the scorer reads is the one tag list, `BENCH_KEY_TABLE` (default
`$LODESTAR_ROOT/kid2-spot-osm-tag-search-api/datasets/SPOT_OSM-tag-bundles.csv`; an older `.xlsx` key table still reads).
The other settings are in `spotbench/config.py`.

---

## 📊 What a run gives

A bench run is a folder `bench/<run>/` under `LODESTAR_WORK`:

- `summary.md` (also printed): one page. ✅/⚠️/❌ per layer, the headline figures against the baseline with the noise
  band (the lowest to the highest of the runs), the failing cases with the hop where they broke and a one-line reason, and
  the cases worse than the baseline.
- `tables.md`: the details, by kind of question, by answerable / partly answerable / unanswerable, by the hop where it
  broke (LLM, tag search, the frontend's conversion code, schema validate, geocode, query API), by area and script, the
  official benchmark by part of the query (areas, entities, properties, relations, spatial terms; dev / held-out / all), and
  one row per failing case (sentence, expected, got).
- `failures.jsonl`: the failing cases with the gold IMR and the IMR the pipeline produced.
- `bench.json`: what ran (the e2e run ids, the official files, the spend of the official runs).

The layers, each pointing at the part that broke:

| Layer | What | Where |
|---|---|---|
| 1 data | row counts against the pinned figures, a fixed sample of rows read again in the `.osm.pbf` extracts, the planet view and its indexes | `spotbench/cases/data.py` |
| 2 tag list | the index file's ids equal to the one list (the tag search's `datasets/SPOT_OSM-tag-bundles.csv`), the list's checks, the index file and Elasticsearch not stale, `GET /bundles` serving the list, every bundle found by one of its own descriptors | `spotbench/cases/taglist.py` |
| 3 query model | the official benchmark, sentence → query, both paths | `benchmarking/`, `spotbench/official.py` |
| 4 services | each service alone with invented input: query API, tag search, the NLP with a stand-in hub, the chat without the model, the frontend's own code; the copies of the IMR schema and the length vectors | `spotbench/cases/`, `python -m e2e schema` |
| 5 end to end | both paths, sentence → map features on the small extracts | `e2e/` |
| 6 dialogues | multi-turn chats to the final map | `e2e/` (set `dialogues`) |
| 7 real prompts | logged prompts, privately (optional) | `python -m e2e real` |

The baseline is `baseline.json`. A quick run is compared with the baseline's dev run restricted to the quick cases. Runs
on another database than the baseline's are shown without a baseline.

---

## 🐛 Regression cases

Every bug fixed so far has a case tagged with its ID (`QA1`, `NLP1`, `CAP-bug1`, ...) at the cheapest layer that shows it,
and the summary names any that comes back. Two kinds:

- the benchmark's own checks (`spotbench/cases/*.py`): a function with invented input against one service of the stack, the
  data or the frontend's code, registered with `@case(name, layer=, target=, bugs=(...), needs=(...))`. The NLP is checked
  alone through a second NLP whose LLM hub is a stand-in (`spotbench/fakehub.py`), so no hub is spent;
- the fix's own unit test in its repository: `spotbench/cases/unit_tests.json` names the IDs, the repository, the test file
  and the test functions. A repository not checked out next to this one is skipped with the reason.

---

## 🩺 The monitor

`./bench monitor` is a long-running loop that watches a SPOT installation and serves a status page (standard library only,
read-only requests only). Every 5 minutes it checks the `/health` of the NLP, chat, tag search and query API, the database
and the LLM hub, and the disk use of every store that keeps records; every hour it runs a canary of 6 fixed, invented
sentences through both paths against the OSM ids they must find; nightly it can run `./bench offline`. It alerts (webhook
or SMTP, off until set) when something turns red and when it turns green again. The dashboard is closed until
`MONITOR_DASHBOARD_PASSWORD` is set. All settings are in `monitor.env.example`; your own `monitor.env` is git-ignored.
Compose project: `monitor/compose.yml`.

---

## 🎬 The demo (`deploy/`)

`deploy/` builds, tests and ships a trimmed copy of the whole pipeline, the analytics app with labelled demo data and the
monitor as separate Compose projects for a small server. `deploy/README.md` is the guide (build, data, local test, server
steps, update, rollback). No tracked file in it names a server, a domain or a secret: those are settings in git-ignored
files, and a test checks it.

---

## 🧪 The official benchmark

`benchmarking/`: the scorer (`python -m benchmarking.evaluate_results`), the runner of the production model
(`python -m benchmarking.run_hub_predictions`, the central NLP's prompt on the LLM hub; `benchmarking.reask_failed` asks
again for rows that failed on the network), `benchmarking.through_nlp_parser` (the answers as the NLP reads them) and
`benchmarking.report` (the scores per part, dev and held-out: every third gold sentence by the hash of its text). The
chat's predictions come from the chat repository's `evaluate.py --jsonl`. The model's answers vary by one to two points of
perfect match from run to run: compare three runs with three.

A same-hour A/B of a prompt or note change:

```bash
./bench ab-export <commit before the change>      # -> $LODESTAR_WORK/oneshot/ab/<commit>/
./bench official --path oneshot --runs 3 --name X-before --nlp $LODESTAR_WORK/oneshot/ab/<commit>
./bench official --path oneshot --runs 3 --name X-after
```

The end-to-end benchmark, the local stack (`e2e/stack.sh up|down|status|counts|import|index|migrate|check|dbdiff`), the
query speed set and the gold set are described in [e2e/README.md](e2e/README.md); the loader and its data contract in
[stack/loader/README.md](stack/loader/README.md).

---

## 🧰 Tests

```bash
./bench offline        # all of the below and the cases, with a summary
uv run --no-project --python 3.13 --with pytest --with jsonschema python -m pytest -q -p no:cacheprovider e2e/tests spotbench/tests
HF_HUB_OFFLINE=1 uv run --no-project --python 3.11 --with pytest==8.0.0 --with-requirements benchmarking/requirements.txt \
  python -m pytest -q -p no:cacheprovider benchmarking/tests      # KEY_TABLE=<sheet.xlsx> for a real key table
```

Some e2e tests need the stack, Docker or the sibling checkouts and are skipped without them; the scorer's tests load
`cross-encoder/nli-deberta-v3-base` (downloaded once into the Hugging Face cache).

CI: `.github/workflows/bench-offline.yml` runs `./bench offline --no-repos`, the layers that need neither the stack nor
the hub. The other SPOT repositories' CI jobs check this repository out next to theirs and run
`./bench offline --repo <name>`.

`./bench offline` fails on a regression case only if it is not listed in `known-failures.txt` (the cases that already
failed on `main` when the repositories were joined); a listed case that fails is counted and named in the summary, and one
that passes needs no change to the file. The file goes when the last listed case passes.

---

## 🧩 Part of the SPOT System

This repository measures the other modules together:
- [`central-nlp-api`](https://github.com/dw-innovation/kid2-spot-central-nlp-api): sentence to structured query
- [`osm-tag-search-api`](https://github.com/dw-innovation/kid2-spot-osm-tag-search-api): phrases to OSM tag bundles
- [`osm-query-api`](https://github.com/dw-innovation/kid2-spot-osm-query-api): the query on the OSM database
- [`frontend`](https://github.com/dw-innovation/kid2-spot-frontend): the map UI and its conversion code

---

## 🔗 Related Docs

- [Main SPOT Repo](https://github.com/dw-innovation/kid2-spot)
- [Try SPOT](https://www.findthatspot.io/)
- [Central NLP API](https://github.com/dw-innovation/kid2-spot-central-nlp-api)
- [OSM Query API](https://github.com/dw-innovation/kid2-spot-osm-query-api)
- [OSM Tag Search API](https://github.com/dw-innovation/kid2-spot-osm-tag-search-api)

---

## 🙌 Contributing

We welcome contributions of all kinds. A new bug fix gets its case in the same change: a `@case` in `spotbench/cases/`
when a service alone shows it, else a line in `spotbench/cases/unit_tests.json` for its unit test.
See [CONTRIBUTING.md](https://github.com/dw-innovation/kid2-spot/blob/main/CONTRIBUTING.md) and the
[Code of Conduct](https://github.com/dw-innovation/kid2-spot/blob/main/CODE_OF_CONDUCT.md) of the main repository.

---

## 📜 License

SPOT is licensed under the [AGPLv3](https://github.com/dw-innovation/kid2-spot/blob/main/LICENSE).
