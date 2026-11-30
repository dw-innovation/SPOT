# SPOT-benchmark

On GitHub: `dw-innovation/SPOT-benchmark` (`git@github.com:dw-innovation/SPOT-benchmark.git`). The local checkout
keeps the folder name `kid2-spot-benchmark`, which the scripts and the other repositories' CI jobs expect next to them.

The benchmark of SPOT in one place and behind one command: the end-to-end benchmark (a sentence
through the whole pipeline to the features on the map, on a local copy of every service with frozen
OpenStreetMap data) and the official benchmark (the language model's structured query against the
282 annotated gold sentences). Both moved here with their history: `e2e/` from `kid2-spot`,
`benchmarking/` from `kid2-spot-datageneration` (which is legacy now).

```
./bench quick                  # starts the stack, the quick set on both paths (1 run), prints the summary
./bench full                   # dev, held-out and dialogues (3 runs each), the official benchmark (3 runs, both paths)
./bench full --real            # ... and 300 logged prompts (private: counts and seconds only)
./bench official [--path oneshot|chat|both] [--runs 3] [--name X] [--nlp DIR]
                               # the official benchmark alone (nothing else on the hub meanwhile): mean, range,
                               # dev, held-out, USD per run; --nlp: the central NLP checkout the one-shot runs on
./bench ab-export <ref>        # the central NLP's app/ and data/ at a commit (git archive, read-only) for --nlp:
                               # a same-hour before/after without a worktree or a checkout
./bench offline [--stack]      # no LLM hub, free: every layer's tests, the contract copies, layers 1, 2 and 4
                               # (with the stack up; --stack starts it) and every fixed bug's regression case
./bench offline --repo <repo>  # only one repository's part: its fixes and the contract copies (its CI job)
./bench cases --bug QA1        # some of the checks and regression cases, one line each (--layer, --target,
                               # --name; --units adds the fixes' unit tests in the repositories)
./bench compare <run> <run>    # two bench runs side by side (or two e2e runs: the harness's own --vs report)
./bench summary <run>          # write and print a run's summary again
./bench baseline <run>         # make a run the baseline the others are compared with (baseline.json)
./bench stack up|down|status|counts [--db osm_full|osm_prod]
./bench monitor [--env FILE]   # the monitor and dashboard (see "The monitor"); --once check|canary|offline|quick|render
```

`./bench quick` and `./bench full` take `--name <run>` (default: the time), `--db` (default
`osm_full`, the whole OSM data, loaded by `stack/loader`) and `--runs`; a step whose output exists is skipped, so the
same command carries on after an interruption. The stack stays up afterwards (`./bench stack down`).

## Layout

The repositories sit side by side (`LODESTAR_ROOT`, default: this repository's parent folder):

```
<root>/kid2-spot-benchmark            this repository
<root>/kid2-spot-osm-query-api        built into the stack; owns the IMR schema and the length vectors
<root>/kid2-spot-central-nlp-api      built into the stack; its prompt and parser for the one-shot official runs
<root>/kid2-spot-osm-tag-search-api   built into the stack; its committed index file fills Elasticsearch
<root>/kid2-spot-frontend             its own conversion code runs in the chat path (Node 22 in Docker)
<root>/SPOT-osm2pgsql-docker          the GitHub importer: imports osm_prod (the old 47-key figures only)
stack/loader/                         this repository's loader: osm_full, the database every measurement
                                      runs on (stack/loader/README.md: the data contract, spotdb.py)
<root>/../Spot-Chatbot                the chat API (built into the stack, runs the chat's official
                                      predictions); its .env gives LLM_API_KEY, LLM_BASE_URL, LLM_MODEL
```

Data, downloads and outputs go to `LODESTAR_WORK` (default `../Spot-Chatbot/data/work`, never
tracked): the extracts under `osm/download/`, the recorded geocoding under `e2e/geocode/`, the e2e
runs under `e2e/runs/<run>/`, the bench runs under `bench/<run>/`. The official gold sheet is in no
repository: `BENCH_GOLD` (default `../Spot-Chatbot/data/goldstandard_testing_dataset.xlsx`, sheet
`BENCH_GOLD_SHEET`, `descriptor_updates_13052026`). The key table the scorer reads is the one tag list,
`BENCH_KEY_TABLE` (default `$LODESTAR_ROOT/kid2-spot-osm-tag-search-api/datasets/SPOT_OSM-tag-bundles.csv`;
an older .xlsx key table still reads).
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
  wording, limit cases, dialogues: success, F1 and cases better / worse, both paths side by side),
  answerable / partly answerable (the gold names parts SPOT cannot express) / unanswerable (G4:
  success, F1 and how often the partly answerable rows state the limit), by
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
| 1 data | row counts against the pinned figures, a fixed sample of rows read again in the .osm.pbf extracts, lines and relations present, the planet view and its indexes | `spotbench/cases/data.py` |
| 2 tag list | ids of the index file equal to the one list (the tag search's `datasets/SPOT_OSM-tag-bundles.csv`), the list's checks (an invented broken row fails and is named by its row), the index file and Elasticsearch not stale, the umbrella's and the chat's copies equal to the list and the datageneration copy retired, `GET /bundles` serving the list (version, ids, filters, 304, 401 without the token), every bundle found by one of its own descriptors | `spotbench/cases/taglist.py` |
| 3 query model | the official benchmark, sentence → query, both paths | `benchmarking/`, `spotbench/official.py` |
| 4 services | each service alone with invented input: the query API (schema, error codes, units, names, areas, clusters), the tag search, the NLP with a stand-in hub, the chat without the model, the frontend's own code; the copies of the IMR schema and the length vectors | `spotbench/cases/`, `python -m e2e schema` |
| 5 end to end | both paths, sentence → map features on the small extracts | `e2e/` |
| 6 dialogues | multi-turn chats to the final map | `e2e/` (set `dialogues`) |
| 7 real prompts | logged prompts, privately (optional) | `python -m e2e real` |

`./bench offline` runs layers 1, 2 and 4 when the stack is up (`./bench stack up`, or `./bench
offline --stack`) and shows them as not run otherwise; `./bench quick` and `./bench full` run them
too (the stack is up anyway; `--no-cases` leaves them out).

## Regression cases

Every bug fixed so far has a case tagged with its ID (`QA1`, `NLP1`, `CAP-bug1`, `RM-hand.17`,
`Scorer-same-name`, ...) at the cheapest layer that shows it, and the summary names any that comes
back (**Came back: QA1.**). Two kinds:

- the benchmark's own checks (`spotbench/cases/*.py`): a function with invented input against one
  service of the stack, the data or the frontend's code, registered with `@case(name, layer=,
  target=, bugs=(...), needs=(...))`. The NLP is checked alone through a second NLP from the stack's
  image whose LLM hub is a stand-in (`spotbench/fakehub.py`): a case says what "the model" answered;
  no hub is spent. `BENCH_NLP_IMAGE` (an older build), `LODESTAR_QUERY_URL`,
  `LODESTAR_TAGSEARCH_URL`, `LODESTAR_FRONTEND` and `BENCH_DATA_DBS` (other databases) point the
  cases at older code, to see a case fail before its fix;
- the fix's own unit test in its repository (the editor, the error records, the scorer, the chat's
  replay patterns, ...): `spotbench/cases/unit_tests.json` names the IDs, the repository, the test
  file and the test functions the fix added; each repository's files run once in its own
  environment (as its README says), and a failing or vanished test names its IDs. A repository not
  checked out next to this one is skipped with the reason.

A failing end-to-end case also names the bugs its kind of question guards (a cluster case: NLP1,
CAP-bug3). A new fix gets its case in the same change: a `@case` in `spotbench/cases/` when a service
alone shows it, else a line in `unit_tests.json` for its unit test.

## The monitor

`./bench monitor` is a long-running loop that watches a SPOT installation and serves a status page. Standard
library only; read-only requests only. In the Lodestar run it was built and tested against the local stack; it is
pointed at the demo (or production) by another settings file, nothing else changes.

What it does, with its defaults (all settings; `monitor.env.example` lists them):

| What | When | Setting |
|---|---|---|
| Availability: the `/health` of the NLP, chat, tag search and query API (and the frontend's `/api/health` when `MONITOR_FRONTEND_URL` is set), plus the database (the query API's `SELECT 1`) and the LLM hub (read from the NLP's health) | every 5 min | `MONITOR_CHECK_INTERVAL=300` |
| Disk use of every store that keeps records (size, limit, share used, records), read from the NLP's and the frontend's health `stores`, and the monitor's own | with each check | warning at 70 % of a store's limit: `MONITOR_WARN_AT=0.7` |
| Canary: 6 fixed, invented sentences (`spotbench/monitor/canary.jsonl`) through both paths, each against the OSM ids it must find (pass at F1 0.8 or more); a case marked `known_weak` (today `c6`, a Macedonian sentence the model sometimes misreads) is shown but not counted towards red | every hour | `MONITOR_CANARY=on`, `MONITOR_CANARY_INTERVAL=3600`, `MONITOR_CANARY_MIN_F1`, `MONITOR_CANARY_MIN_PASS=0.6` |
| `./bench offline` (no hub) | nightly at 03:00 UTC | `MONITOR_NIGHTLY_OFFLINE=on`, `MONITOR_NIGHTLY_HOUR` |
| `./bench quick` (costs hub calls) | nightly | `MONITOR_NIGHTLY_QUICK=off` |
| Alerts when something turns red (a service, the canary, a store at its warning level) and when it turns green again | on change | off until `MONITOR_ALERT_WEBHOOK` (JSON `{"text","key","state"}`, works with Slack and Mattermost incoming webhooks) or `MONITOR_SMTP_*` is set |
| The dashboard | after each check | closed (503) until `MONITOR_DASHBOARD_PASSWORD` is set; HTTP Basic Auth, user `MONITOR_DASHBOARD_USER` (`spot`) |

A service turns red after 2 bad checks in a row (`MONITOR_ALERT_AFTER`; one dropped request, such as this
host's DNS failing now and then, is no alert) and green after one good one. A store is a warning at once.

**Safe by design.** Only `GET /health` and the canary's read-only calls (sentence to the NLP or chat, validate,
run). No write, no share link, no sign-in. Every request carries the read-only token (`MONITOR_TOKEN`, scope
`monitor`) and `X-Spot-User: monitor`; the NLP records the canary's calls under the username `monitor`
whatever the body says, and the analytics exports and counts leave that username out (tests in both
repositories). At most 1 request per second to one service (`MONITOR_MIN_GAP`), one pace shared by the checks, the canary and the frontend code's tag
search calls, whatever thread they run in; the canary's token goes only into the frontend bridge's own environment, 10 s timeout per request (`MONITOR_TIMEOUT`), no retries. No personal data: the canary's sentences
are invented, the store holds no text from users. Settings and the token are in `monitor.env` (git-ignored; only
`monitor.env.example`, with placeholders, is committed).

**Results.** One SQLite file, `monitor.sqlite`, and the dashboard `dashboard/index.html`, in `MONITOR_FOLDER`
(default `$LODESTAR_WORK/monitor/`, git-ignored). No expiry; like the services' stores it has a disk limit
(`MONITOR_DISK_LIMIT`, default 5 % of the disk, or `500MB`) and the oldest results go first. The last canary run's
full rows are in `canary-last.jsonl` next to it. The dashboard shows per service up/down, the last response
time, uptime over 24 h and 7 days; per store size, limit, share used, the 7-day trend and the days left at that
rate; the canary per case and path with trends of success, F1 and latency; the latest nightly benchmark summary
and its detail tables; the last alerts.

**Setup on a VM** (session 36a deploys it for the demo as the Compose project `spot-monitor`):

1. Make the token on a machine that knows the services' secret, valid 90 days (renew it before):
   `SERVICE_TOKEN_SECRET=<secret> python3 app/service_auth.py mint --sub monitor --scope monitor --days 90`
   (the query API's `app/service_auth.py`). The monitor never holds the secret.
2. `cp monitor.env.example monitor.env` and set the four service addresses (what the VM can reach: the NLP, chat,
   tag search and query API `/health`, and the frontend's `/api/health` if watched), `MONITOR_TOKEN` and
   `MONITOR_DASHBOARD_PASSWORD`. The canary's chat path runs the frontend's own conversion code with Node 22:
   check the frontend out next to this repository, with `node_modules` installed (`MONITOR_FRONTEND_SRC` for the
   Compose file, `MONITOR_FRONTEND_CHECKOUT` otherwise); and the canary's areas are served from the recorded
   geocoding in `spotbench/monitor/geocode/`, so the VM calls no geocoder. The canary expects the OSM ids of
   `osm_full` on the Cologne, Leverkusen, Bergisch Gladbach, Ohrid and Skopje extracts (`c6` is the gold case
   `g106`, written in Macedonian): on other data, change
   `canary.jsonl` (give `"expect": {"min_count": n, "tags": [["amenity", "cinema"]]}` where the ids are not known).
3. Start: `docker compose -f monitor/compose.yml up -d --build` (Compose project `spot-monitor`, on the host's
   network, so the addresses in `monitor.env` are as the VM sees them; the dashboard on
   `127.0.0.1:8088`, so a reverse proxy does the TLS; the password is the monitor's own Basic Auth, so the proxy
   needs none). Stop: `docker compose -f monitor/compose.yml down` (the volume `monitor-data` keeps the results).
   Without Docker: `./bench monitor --env monitor.env`.
4. One round by hand, to see it work: `./bench monitor --once check` (or `canary`, `offline`, `render`).
5. Alerts: put the webhook URL (or the SMTP settings) in `monitor.env` and restart; until then the events are
   written down in the dashboard with "off".
6. The nightly `./bench offline` needs the other repositories and `uv` next to this one; in the container it
   records "not run" with the reason unless they are mounted. Set `MONITOR_NIGHTLY_OFFLINE=off` where they are not.

**Hub cost of the canary** (measured in session 23b from the responses' `usage`, GPT-oss-120b at list prices
0.15 / 0.60 USD per million tokens): a one-shot case is 1 call with about 5,400 tokens in and 270 out, about
0.00097 USD; a chat case is 2 calls with about 20,000 tokens in and 215 out together, about 0.0031 USD. The
default is 6 cases on both paths every hour: about 0.0246 USD per run, 0.59 USD per day, **about 17.7 USD per
month**. `MONITOR_CANARY_INTERVAL` scales it (every 2 hours: about 8.9 USD); the nightly `./bench quick` would add
40 cases on both paths per night (about 0.16 USD each night). The dashboard shows the estimate for the settings in
force (`MONITOR_COST_ONESHOT_USD`, `MONITOR_COST_CHAT_USD`).

## The demo (`deploy/`)

`deploy/` builds, tests and ships a trimmed copy of the whole pipeline, the analytics app with labelled demo data and this
monitor as separate Compose projects for a small private server: `deploy/README.md` is the guide (build, data, local test, the
server steps, update, rollback). The monitor's status page there has a second tab to the analytics app and shows weekly counts of
refused messages per category and of self-harm flags per rule (`MONITOR_MONGO_URI`, `MONITOR_MONGO_DB`, `MONITOR_ANALYTICS_URL`;
counts only, off when unset).

## CI

`.github/workflows/bench-offline.yml` runs `./bench offline --no-repos` (the layers without the
stack) once this repository is on GitHub. The SPOT repositories that have CI got a job `Bench`
(`.github/workflows/bench.yml`) that checks out this repository next to theirs and runs `./bench
offline --repo <name>`; it waits (a notice, and passes) until `dw-innovation/SPOT-benchmark`
can be read.

The baseline is `baseline.json` (a bench run's name and its e2e runs and official files under
`LODESTAR_WORK`). A quick run is compared with the baseline's dev run restricted to the quick
cases (the quick set is a part of dev). Runs on another database than the baseline's are shown
without a baseline.

## The data and its loader

`stack/loader/README.md`: our own loader for the whole OSM data (all tags, every kind of object, no
filter) into the table the query API reads, the data contract any importer must meet (the
`TABLE_VIEW` columns, geometry kinds, indexes), `spotdb.py check` for one database and `spotdb.py
diff` for two (e.g. ours and another importer's on the same extracts). `e2e/stack.sh import` loads
`osm_full` with it, and loads it again by itself when the loader's files changed.

## The end-to-end benchmark

`e2e/README.md`: the local stack (`e2e/stack.sh up|down|status|counts|import|index|migrate|check|dbdiff`), the query speed set (`python -m e2e speed run --name <n> [--area city|mid] [--runs N]`, then `speed compare <a> <b>`), the harness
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

The one-shot runner sends what the central NLP sends: `run_hub_predictions --nlp <checkout>` reads
that checkout's `data/prompt.txt` and builds each user message with that checkout's own
`app/hints.py` (the notes some sentences get; `NLP_HINTS` as in the service; a checkout without the
file gets the plain `SENTENCE: ...\n\nOUTPUT:`). `through_nlp_parser` leaves out an entity's `size`
and `top`, as the chat's `evaluate.benchmark_yaml` does (the scorer cannot read them; the gold has
none), so both paths reach the scorer alike. A same-hour A/B of a prompt or note change:

```
./bench ab-export <commit before the change>      # -> $LODESTAR_WORK/oneshot/ab/<commit>/
./bench official --path oneshot --runs 3 --name X-before --nlp $LODESTAR_WORK/oneshot/ab/<commit>
./bench official --path oneshot --runs 3 --name X-after                # the checkout next to this one
```

## Tests

```
./bench offline                                                        # all of the below and the cases, with a summary
uv run --no-project --python 3.13 --with pytest --with jsonschema python -m pytest -q -p no:cacheprovider e2e/tests spotbench/tests
HF_HUB_OFFLINE=1 uv run --no-project --python 3.11 --with pytest==8.0.0 --with-requirements benchmarking/requirements.txt \
  python -m pytest -q -p no:cacheprovider benchmarking/tests                # KEY_TABLE=<sheet.xlsx> for a real key table
```

Some e2e tests need the stack, Docker or the sibling checkouts and are skipped without them; the
scorer's tests load `cross-encoder/nli-deberta-v3-base` (downloaded once into the Hugging Face cache).

This repository has no remote yet: it is local until the team decides where it goes.
