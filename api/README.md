# SPOT API

The one service that is to replace the four (chat, NLP, OSM query, tag search) and, later, the website's API routes.
One FastAPI application, one package `spot_api`, Python 3.12, pydantic 2. This first step holds only what every
module shares; the modules move in one by one, each in its own step.

    spot_api/app.py          create_app(modules): the application; /health (the modules added up) and /live
    spot_api/main.py         uvicorn spot_api.main:app (the modules are listed here as they move in)
    spot_api/common/
        config.py            settings, read when the service starts; the old names are aliases for one release
        service_auth.py      the service token (HS256 JWT, standard library); the one copy of the check
        auth.py              the token as one middleware (the 401 body the three services gave)
        health.py            health checks per module, bounded, never raising
        mongo.py             the Mongo client, made on first use
        logs.py              logging, set up at start; bearer tokens and keys never reach a line

    spot_api/tagsearch/      the tag search (step 94): `search_osm_tag_v2`, `bundles`, `bundles/{id}`, `color_mapping`; the
                             health checks `elasticsearch` and `model`; `from spot_api.tagsearch import search` for the
                             other modules (a plain call). The sentence transformer loads once, on the first search.
    spot_api/query/          the OSM query (step 95): `/validate-spot-query`, `/get-pg-query`, `/run-spot-query` and the health
                             check `database`; `lib/` is the old service's SQL builder, moved as it was; `request_state.py` is
                             the old `flask.g`; `module.py` wires it without importing the driver; the driver stays psycopg2
    spot_api/nlp/            the NLP (step 96): `POST /transform-sentence-to-imr`, the health checks `tagSearch`, `llmHub` and
                             `mongodb` with the old body's `model`, `stores` and `prompt`; the tag search is a Python call
                             (`spot_api.tagsearch.search`), run in a thread; the LLM client, the prompt, the Mongo client and the
                             debug log are made on first use or at the start, never at import
    spot_api/chat/           the chat (step 97): `POST /chat` and `POST /validate` behind the chat's own key (`SPOT_API_KEY`) or a
                             service token (the shared token check leaves these two paths to it), the health keys `chat`,
                             `model` and `chatModel` (the chat's model name, which the website reads; the NLP's is
                             `nlpModel`) and, with `SPOT_DEBUG` set, `chatDebug`; the tag search is a Python call
                             (`tag_search.py`: `spot_api.tagsearch.search`, in a thread, with the old cache and two-minute back-off);
                             the query has a Python interface too (`spot_api.query.run(path, imr)`, put on the context as
                             `ctx.services["query"]`; the chat does not call it yet, it builds its queries itself). The settings are
                             read when the service starts (`main.configure()`), never at import. **The rate limit (`SPOT_RATE_LIMIT`,
                             30 chat calls a minute and user) is counted in the memory of the one process**: the API runs as one
                             process, so it is the API's limit; with more workers or containers each counts alone
    spot_api/web/            the website's routes that read and write its MongoDB (step 98): `/api/consent` (GET, POST),
                             `/api/saveSession`, `/api/getSession`, `/api/saveFeedback`, `/api/signal`, `/api/reportFlag`,
                             `/api/trackError`, at their old paths with their old answers, records, TTL indexes and disk limit.
                             The website forwards `/api/*` except next-auth's `/api/auth/*` here (a fallback rewrite in
                             `frontend/next.config.js`, `SPOT_API_URL`). Who is signed in comes from next-auth's session cookie
                             (`session.py`: next-auth 4's JWE, `dir` + `A256GCM`, its HKDF key from `NEXTAUTH_SECRET`, the cookie
                             name by `NEXTAUTH_URL`, chunks `.0`, `.1`, 15 s of clock skew); these paths never take a service
                             token (the module claims `/api/` from the shared check, an unknown path there is a 404). `jsjson.py`
                             reads and writes JSON as the website's JavaScript did (number types, key order, lone surrogates).
                             **The `trackError` limit (30 a minute and user) is counted in the one process, as the chat's**
    tools/build_index/       fills the Elasticsearch indices (not part of the service or its image); its own
                             requirements, the only place that needs docarray

Nothing loads, connects or raises when the package is imported (`tests/test_import_free.py`). The settings are read
and checked when the service starts, and a bad one stops the start with all of them named.

## Settings

| Name | Old name (still read) | Default |
| --- | --- | --- |
| `SERVICE_TOKEN_SECRET`, `SERVICE_AUTH` | the same | the check is on; at least 16 characters |
| `SPOT_MONGO_URI` | `MONGO_URI` | none |
| `SPOT_MONGO_DB` | `MONGO_DB_NAME` | none |
| `SPOT_MONGO_COLLECTION` | `MONGO_COLLECTION_NAME` | none |
| `SPOT_MONGO_TIMEOUT_MS` | `MONGODB_SERVER_SELECTION_TIMEOUT_MS` | 5000 |
| `SPOT_HEALTH_TIMEOUT_SECONDS` | `HEALTH_TIMEOUT_SECONDS` | 5 |
| `SPOT_LOG_LEVEL`, `SPOT_LOG_FILE` | `LOG_LEVEL`, `LOG_FILE` | INFO, standard error |
| `DATABASE_NAME`, `DATABASE_USER`, `DATABASE_PASSWORD`, `DATABASE_HOST`, `DATABASE_PORT`, `DATABASE_POOL_MAX` (default 20, the query's connection pool; a junk value stops the start), `TABLE_VIEW`, `TIMEOUT` (required; a start without them is refused, all named), and the old query's others (`MAX_AREA`, `AREA_COUNT*`, `TAG_TOKENS`, `NAME_MATCH`, `OPENING_HOURS*`, `TEMP_TABLES`, `TEMP_BUFFERS`, `RESPONSE_AREA`, `ENVIRONMENT`, ...) | unchanged (query); `JWT_SECRET` and `AUTH_ENABLED` are read as before; `SPOT_QUERY_ASSETS` names the folder with `schemas/` and `sql/` (the image sets it) | as the query's README |
| `LLMHUB_ENDPOINT`, `LLMHUB_MODEL`, `LLMHUB_KEY` (required), `LLMHUB_TIMEOUT_SECONDS`, `LLMHUB_NO_CACHE`, `MAX_RETRIES`, `REQUEST_BUDGET_SECONDS`, `MAX_SENTENCE_CHARS`, `LOG_WAIT_SECONDS`, `LOG_DISK_LIMIT`, `LOG_PRUNE_INTERVAL_SECONDS`, `NLP_RECORD_TEXT`, `PROMPT_FILE`, `TAG_SEARCH_TIMEOUT_SECONDS` (the NLP; `SPOT_MONGO_URI`, `SPOT_MONGO_DB` and `SPOT_MONGO_COLLECTION` are required with it) | unchanged (NLP); `SPOT_NLP_ASSETS` names the folder with `schemas/` and `data/` (the image sets it); `SEARCH_ENDPOINT`, `COLOR_BUNDLE_SEARCH` and `TAG_SEARCH_VERIFY_TLS` are not read any more (the tag search is in the process) | as the NLP's README |
| `SEARCH_ENGINE_HOST` (`ELASTICSEARCH_URL`), `SEARCH_ENGINE_USER`, `SEARCH_ENGINE_PASSWORD`, `MANUAL_MAPPING`, `COLOR_MAPPING`, `SEARCH_FUSION_WEIGHT`, `SEARCH_NO_MATCH`, `SENT_TRANSFORMER`, `BUNDLE_LIST` | unchanged (tag search) | as the tag search's README; `PORT` is the container's |

| `SPOT_API_KEY`, `SPOT_HISTORY_SECRET`, `SPOT_DEBUG`, `SPOT_RATE_LIMIT`, `SPOT_CHAT_ENABLED`, `SPOT_GUARD_MODEL`, `SPOT_GUARD_MODE`, `SPOT_GUARD_TIMEOUT`, `LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL`, `LLM_MODELS`, `LLM_TEMPERATURE`, `LLM_REASONING_EFFORT`, `LLM_MAX_TOOL_ROUNDS`, `LLM_TIMEOUT`, `LLM_TURN_TIMEOUT`, `LLM_NO_CACHE`, `SPOT_TAG_CANDIDATES`, `SPOT_EXAMPLES`, `SPOT_MAX_ENTITIES`, `SPOT_MAX_PROPERTIES`, `SPOT_BUNDLES_PATH`, `SPOT_COLOURS_PATH`, and the photo search's `SPOT_IMAGE_UPLOAD` (off), `SPOT_IMAGE_MODEL`, `SPOT_IMAGE_LIMIT_USER_DAY`, `SPOT_IMAGE_LIMIT_USER_MONTH`, `SPOT_IMAGE_LIMIT_GLOBAL_DAY`, `SPOT_IMAGE_LIMIT_GLOBAL_DAY_EUR`, `SPOT_IMAGE_WIDE_KM`, `SPOT_IMAGE_MAX_FETCH_KM`, `SPOT_IMAGE_OVERPASS_URL`, `SPOT_IMAGE_OVERPASS_TIMEOUT`, `SPOT_IMAGE_GEOCODER_URL` (the chat) | unchanged (chat); `SPOT_IMAGE_COUNTS` (`query`, the default, or `overpass`) replaces the old `SPOT_IMAGE_COUNTS_URL`: the object counts of a photo search are one call into the query module in the same process; the photo search needs `requirements-image.txt` (the image: `--build-arg IMAGE_UPLOAD=on`); `SPOT_CHAT_ASSETS` names the folder with `data/` (the image sets it); `SPOT_TAG_SEARCH_URL`: only the empty value means something now (it switches the tag search off), an address is ignored; `SPOT_TAG_SEARCH_TIMEOUT` (4) and `SPOT_TAG_SEARCH_COLD_TIMEOUT` (60, for the call that loads the model); `SPOT_CORS_ORIGINS` is not read any more (no CORS) | as the chat's README |

| `NEXTAUTH_SECRET` (else `AUTH_SECRET`), `NEXTAUTH_URL` (`VERCEL`, `AUTH_TRUST_HOST`), `APP_SALT`, `TEST_ACCOUNTS`, `MONGODB_URI`, `MONGODB_DBNAME`, `MONGODB_MAX_POOL_SIZE`, `MONGODB_SERVER_SELECTION_TIMEOUT_MS`, `SESSION_TTL_DAYS`, `ERROR_RECORD_TTL_DAYS`, `REQUEST_LOG_TTL_DAYS`, `REQUEST_LOG`, `LOG_DISK_LIMIT`, `LOG_PRUNE_INTERVAL_SECONDS`, `VERCEL_GIT_COMMIT_SHA` (the website's routes) | the website's names, unchanged; **each must have the website's value** (another secret or URL signs no one in, another salt gives other user ids, an unset retention day setting drops the expiry index the website made). `LOG_DISK_LIMIT` and `LOG_PRUNE_INTERVAL_SECONDS` are the NLP's too (the demo gives both the same). Without a secret the routes that read the session answer 500, as the website's did; a junk disk limit, retention or Mongo number stops the start | as the website's README |
| `SPOT_TRANSFORM_PATH`, `NLP_MODEL`, `ENVIRONMENT`, `SPOT_CHAT_API_KEY`, `UPSTREAM_TIMEOUT_MS`, `TAG_SEARCH_TIMEOUT_MS`, `GEOCODER`, `NOMINATIM_API` (`NEXT_PUBLIC_NOMINATIM_API`), `MAPTILER_KEY`, `HEALTH_TOKEN` (the website's service routes: transformSentence, queryOSM, validateQuery, areas, geocode, chatModel, health) | the website's names; `SPOT_TRANSFORM_PATH` takes the place of `SPOT_CHAT_API` (whose being set chose the chat path); `NLP_API`, `OSM_API` and `SPOT_TAG_SEARCH_URL` are not read (the modules are in the process). **`HEALTH_TOKEN` must have the website's value** (the monitor's deep health check sends it) | `chat`, `llmhub`, `production`, none, 50000, 10000, `maptiler`, none, none, none (`?deep=1` is open without it) |

A module adds its own settings the same way (`config.read`), so that the aliases work alike everywhere.

## Layout

    spot_api/        the code (common, tagsearch, query, nlp, chat, web)
    data/            what the modules read at run time, one folder per module (tagsearch, query, nlp, chat); the image copies it
    tools/           the scripts: chat/ (evaluate.py, run_testsets.py, guard_eval.py, benchmark_report.py, release_gate.py,
                     log_summary.py, the Gradio demo, the test sets), build_index/, nlp/, query/
    docs/            the old services' READMEs and settings samples (chat, tagsearch, query, nlp) and their licences
    tests/           the API's own tests; tests/legacy/ the four old suites

The modules find their data in `data/<module>` unless a setting names another folder (`SPOT_QUERY_ASSETS`, `SPOT_NLP_ASSETS`,
`SPOT_CHAT_ASSETS`, `SPOT_TAGSEARCH_DATA`; `SPOT_CHAT_ENV_FILE` for a developer's `.env`, default `tools/chat/.env`).

## Tests

    cd api
    pip install -r requirements-dev.txt
    python -m pytest -q

Each old service's own tests (in `tests/legacy/<service>/`, with their own `pytest.ini`) run against the API, one pytest process per service (their module names clash):

    python tests/legacy/run.py --list
    python tests/legacy/run.py nlp          # the NLP's suite, from its folder, with its module names pointed at spot_api

A service that has not moved in has no aliases yet, so its suite runs against its own code (the baseline). When a step
moves a service in, it fills that service's `aliases` in `tests/legacy/services.py` and the same suite tests the API.
The tag search's suite needs torch (CPU wheel first: `pip install --index-url https://download.pytorch.org/whl/cpu torch`) and runs
against the API since step 94; the tag list check is `python -m spot_api.tagsearch.bundle_sheet --check` (from `api/`). The NLP's suite runs against the API since step 96 (`tests/legacy/nlp_compat.py` opens the debug log that the old module opened at import; `services.py` lists the 17 tests left out, each with its reason). The chat's suite runs against the API since step 97 (`tests/legacy/chat_compat.py` configures the module each time an old test imports `api`, as its import did; the `fresh` rule `spot_api.chat:api:alone` makes only that module again; `services.py` lists the 5 tests left out, each with its reason). The query's suite runs against the API since step 95 (its tests use Flask's test client and `flask.g`: `tests/legacy/query_compat.py` stands in for them); with `QUERY_API_TEST_DB` set (a PostGIS server, `tools/query/test-db.sh`) its database tests run too.

The sign-in check is tested with session cookies that next-auth itself made: `tests/fixtures/nextauth/tokens.json`, made by
`tests/fixtures/nextauth/mint.mjs` with the website's own next-auth (and its verdict on each cookie). After a change of
next-auth or jose in `frontend/pnpm-lock.yaml` (a test says so), make it again, from `frontend/` after `pnpm install`:

    docker run --rm --network host -u $(id -u):$(id -g) -v "$PWD/..:/repo" -w /repo/frontend node:22.21.1 \
        sh -c 'node ../api/tests/fixtures/nextauth/mint.mjs > ../api/tests/fixtures/nextauth/tokens.json'

## Image

    docker build -t spot-api api      # the image's context is api/ (its data folders: data/<module>/)
    docker run --rm -p 8080:8080 -e SERVICE_AUTH=off \
        -e DATABASE_NAME=osm -e DATABASE_USER=postgres -e DATABASE_PASSWORD=... -e DATABASE_HOST=... -e DATABASE_PORT=5432 \
        -e TABLE_VIEW=planet -e TIMEOUT=20000 spot-api     # the query module refuses to start without these

The image runs as a fixed non-root user, answers `/live` for its health check, and writes no access log.
