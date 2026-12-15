<img width="1280" height="200" alt="Github-Banner_spot" src="https://github.com/user-attachments/assets/bec5a984-2f1f-44e7-b50d-cc6354d823cd" />

# 💬 SPOT Chat API

**Build a SPOT search query by chatting — and keep refining it.**
This module turns a conversation into a structured SPOT query (area, entities, relations) instead
of translating a single sentence in one shot. Users can correct, extend and narrow their search
over several messages: *"make it 200 m"*, *"add a bus stop nearby"*, *"search in Bonn instead"*.

The output is the same YAML the rest of SPOT already consumes, so it plugs into
[`osm-tag-search-api`](https://github.com/dw-innovation/SPOT-osm-tag-search-api) and
[`osm-query-api`](https://github.com/dw-innovation/SPOT-osm-query-api) unchanged.

---

## ✨ Key Features

- 💬 Multi-turn chat instead of one-shot translation — with undo and manual edits
- 🧰 The model never writes YAML directly: every change goes through validated tools
- 🏷️ Grounded in SPOT's tag bundles — object names, properties and colours are checked against the
  descriptor tables and [SPOT's tag search](https://tags.findthatspot.io/)
- 📏 Relative spatial terms ("next to", "nearby") resolved from SPOT's official lookup table
- 🛡️ Safeguards: searches with a stated harmful purpose and off-topic messages are declined, with
  a supportive reply and a helpline link for self-harm; signed chat history, plain-text replies,
  a kill switch and an optional second check by a guard model
- ✅ Opening hours as a need: the property "opening hours" takes "open now", "open sunday 14:30" or
  "open 22:00" (`spot_chat/query.py`, `opening_need`; the tool note of the property tells the model); the
  query API reads the tag, "open until midnight" and "open late" are still a limit
- 🚧 Says what a search cannot express (directions, minimum distances, open until a time, …) instead
  of dropping it silently
- 🤖 Works with any OpenAI-compatible endpoint (GPT-OSS, GPT-5, local Ollama, …) — no fine-tuning
- 🐳 Stateless, Dockerized HTTP API
- 📊 Benchmark runner against the gold standard, exporting SPOT's JSONL result format
- 🧪 Behaviour test sets for refusals, prompt injection, multi-turn chats and unsupported requests

---

## 📦 Architecture Overview

```
SPOT-chat-api/
├── api.py                  # HTTP API (FastAPI): /chat, /validate, /health
├── app.py                  # Gradio demo UI (Hugging Face Space)
├── spot_chat/
│   ├── agent.py            # chat loop: LLM → tool calls → reply
│   ├── tools.py            # the 13 tools the model may call
│   ├── policy.py           # what is declined, and what the query cannot express
│   ├── query.py            # validation & normalisation of the query
│   ├── descriptors.py      # SPOT tag bundles: lookup, message scan, suggestions
│   ├── tag_search.py       # client for the SPOT tag search API
│   ├── prompts.py          # system prompt (partly generated from the tables)
│   ├── schema.py           # units, spatial terms, operators, limits
│   ├── guard.py            # optional second check of each turn by another model
│   └── compare.py          # scoring against the gold standard
├── data/                   # tag bundles + colour table
├── evaluate.py             # benchmark runner
├── benchmark_report.py     # official benchmark scores per part of the gold set (dev / held-out)
├── testsets/               # behaviour test sets: refusals, injection, multi-turn, limits
├── run_testsets.py         # runs the test sets against the model
├── release_gate.py         # compares two test runs before a prompt or model change ships
├── guard_eval.py           # scores a guard model on the test sets
├── log_summary.py          # weekly outcome counts from the API log
├── Dockerfile / docker-compose.yml
└── API.md                  # request/response reference for frontend devs
```

---

## 🚀 Quickstart

### With Docker

```bash
git clone https://github.com/dw-innovation/SPOT-chat-api.git
cd SPOT-chat-api
cp .env.example .env        # fill in LLM_API_KEY and LLM_BASE_URL
docker compose up --build   # http://localhost:8000
```

Interactive API docs: `http://localhost:8000/docs` (start with `SPOT_DEBUG=1`)

### Locally

```bash
pip install -r requirements.txt -r requirements-api.txt
uvicorn api:app --reload        # API on http://localhost:8000
```

```bash
pip install "gradio==6.28.0"
python app.py                   # demo UI on http://localhost:7860
```

---

## ⚙️ Environment Variables

Copy `.env.example` to `.env` and fill it in.

### Language model

| Variable | Description |
|----------|-------------|
| `LLM_API_KEY` | API key of the OpenAI-compatible endpoint. |
| `LLM_BASE_URL` | Endpoint URL, e.g. `https://…/v1` or `http://localhost:11434/v1` for Ollama. |
| `LLM_MODEL` | Model name (default `GPT-oss-120b`). |
| `LLM_MODELS` | Optional comma-separated list; adds a model picker to the demo UI. |
| `LLM_TEMPERATURE` | Optional, `0` recommended for reproducible benchmarks. |
| `LLM_REASONING_EFFORT` | Optional, `low`/`medium`/`high` for reasoning models. |
| `LLM_MAX_TOOL_ROUNDS` | Tool-call rounds per message (default `8`). |
| `LLM_TIMEOUT` | Request timeout in seconds (default `120`). |
| `LLM_NO_CACHE` | `1` asks a LiteLLM proxy for a fresh answer instead of a stored one (also `--no-cache` on `evaluate.py` and `run_testsets.py`). Use it for test runs: with the cache, a repeated run returns the first run's answers. Leave unset for servers that reject unknown fields. |
| `LLM_TURN_TIMEOUT` | Limit in seconds for a whole chat turn, all tool rounds together. The API default is 45 (below the frontend's 50 s abort), `0` switches it off; the command-line tools have no limit unless set. The tools' own time counts too (a turn ends between two tool calls when nothing is left). The API answers 504 when it is reached. A negative or junk value, like a junk `LLM_TIMEOUT`, `LLM_MAX_TOOL_ROUNDS`, `SPOT_RATE_LIMIT` or `SPOT_GUARD_TIMEOUT`, stops the start with a message naming it. While it is set, failed model calls are not retried automatically. |

### SPOT tables & services

| Variable | Description |
|----------|-------------|
| `SPOT_TAG_SEARCH_URL` | Tag search endpoint, default `https://tags.findthatspot.io/api/search`; empty disables it. |
| `SPOT_TAG_SEARCH_TIMEOUT` | Seconds to wait for the tag search (default `4`); the local table is used if it does not answer. |
| `SPOT_EXAMPLES` | `both` (default, also when empty or unknown): the system prompt keeps its fixed examples, and the note of each user turn adds the 3 to 5 worked examples of `spot_chat/example_bank.yaml` (64 invented turns with their checked tool calls) whose message is most like the user's, by word overlap (BM25; numbers, distances, quotes, scripts, the language and whether a query exists count too), about 1,340 bytes per turn; `fixed`: the chat as before the retrieved examples, byte for byte. Same-hour A/B (official chat 3 runs each): dev 69.5 (fixed) / 71.6 (both), rows right in all 3 runs 121 / 130 of 198, cost per run USD 1.36 / 1.46, median seconds per sentence 4.6 / 5.2; `both` held the conversation suite's gate. The bank holds no gold, e2e, suite or real sentence (the copy test in `tests/test_reliability_s10.py` and the benchmark's `e2e/tests/test_examples_rl10.py`); every call runs with the real tools in the tests. |
| `SPOT_TAG_CANDIDATES` | `on` (default): the tag search's candidates with scores in the tools' notes (which say what to do with them; the system prompt does not change), in a follow-up's user turn and as `tag_candidates` in the API's answer; `off`: the note of before (the first three readings, no scores, the user's word always kept). |
| `SPOT_BUNDLES_PATH` | Tag-bundle table (.csv or .xlsx), default `data/SPOT_OSM-tag-bundles.csv`. |
| `SPOT_COLOURS_PATH` | Colour table, default `data/spot_colours.csv`. |
| `SPOT_MAX_ENTITIES`, `SPOT_MAX_PROPERTIES` | Query size: at most `5` objects and `3` details per object by default. |
| `SPOT_INCLUDE_SPATIAL_TERM` | `1` also writes the spatial term ("next to") into the YAML; by default only its distance. |

> `data/SPOT_OSM-tag-bundles.csv` is a generated copy of the one tag list, the tag search repository's
> `datasets/SPOT_OSM-tag-bundles.csv` (edited there through pull requests; its README says how).
> After a change there: `python3 scripts/tag_list.py` (`--check` exits 1 when the copy drifts). Names
> the file does not contain cannot be suggested to the model. `data/SPOT_OSM-tag-bundles.xlsx` is the
> bundle lab's key table of 26 Nov 2026, kept for the bundle history; the chat does not read it.

### API server

| Variable | Description |
|----------|-------------|
| `SERVICE_TOKEN_SECRET` | **Secret**, 16 characters or more, shared by the SPOT services. `/chat` and `/validate` need `Authorization: Bearer <service token>` signed with it; without it (and without `SPOT_API_KEY`) the server does not start. `python spot_chat/service_auth.py mint --sub monitor --scope monitor --days 90` makes a read-only token for a monitor. |
| `SERVICE_AUTH` | `on` (default) or `off`: open, local development only. |
| `SPOT_API_KEY` | The older way: with it set, a request may carry the header `X-API-Key: <value>` instead of the token. |
| `SPOT_CORS_ORIGINS` | Comma-separated origins for browser calls (default `*`). |
| `SPOT_RATE_LIMIT` | `/chat` calls per minute (default `30`, `0` = off), per user if the caller sends the key and `X-Spot-User`, otherwise per client address. |
| `SPOT_DEBUG` | `1` enables `/docs`, fills `tool_calls` and makes `/health` detailed. Leave unset in production. |
| `SPOT_HISTORY_SECRET` | Key for signing the assistant turns in `history`. Unset: derived from `SPOT_API_KEY`; with neither, histories are not signed. |
| `SPOT_CHAT_ENABLED` | `false` switches `/chat` off (503); the kill switch. Default `true`. |
| `SPOT_GUARD_MODEL` | A second model that checks every turn after the response and logs whether it agrees. Log-only; off when unset. |
| `SPOT_GUARD_MODE` | `log` (default): the guard only logs. `block` (not decided yet): the guard reads the turn before the response and declines it with its category (violence, targeting people, crime, hate, self-harm; never off-topic) when the chat model answered; a guard that fails or takes longer than `SPOT_GUARD_TIMEOUT` (default 10 s, and never past what is left of the 49 s of the turn) never blocks. Any other value stops the start. |

Requests are capped (message 2,000 characters, 200 history messages, 256 kB), `history` takes
only `user` and `assistant` turns, and `model` must be one of `LLM_MODELS`. See "Going public"
in [API.md](./API.md) for what a public deployment has to add.

---

## 🔌 API

**The server keeps no state.** Every call carries the current query and the chat history, and gets
the updated ones back. Keep both in the frontend and send them again with the next message, so
restarts and multiple instances lose nothing — and users can edit the query in between.

### `POST /chat`

```jsonc
{
  "message": "show me all bars next to rivers in cologne",  // required
  "query": null,        // query from the previous response; null starts a new search
  "query_yaml": null,   // alternative to "query": the same as a YAML string
  "history": [],        // previous turns: {"role": "user"|"assistant", "content": "..."}
  "model": null         // optional model override
}
```

```jsonc
{
  "reply": "Bars within 50 m of a river in Cologne. I used 50 m for \"next to\".",
  "query": {
    "area": {"type": "area", "value": "Cologne"},
    "entities": [
      {"id": 0, "name": "bar", "type": "nwr"},
      {"id": 1, "name": "river", "type": "nwr"}
    ],
    "relations": [
      {"source": 0, "target": 1, "type": "distance", "value": "50 m"}
    ]
  },
  "query_yaml": "area:\n  type: area\n  value: Cologne\n…",
  "changed": true,     // false if the turn changed nothing (e.g. the user asked a question)
  "history": [ … ],    // send this back with the next message
  "tool_calls": [      // what the model did — only with SPOT_DEBUG=1, otherwise []
    {"name": "new_query", "ok": true, "message": "Started a new query with 2 entities and 1 relations.",
     "arguments": { … }, "warnings": [], "notes": []}
  ],
  "refusal": null,     // set when the message was declined: {"category", "locked", "url"}
  "limitations": []    // parts of the request the query cannot express
}
```

Show `reply` in the chat, draw the map from `query`, and redraw when `changed` is `true`.

The assistant declines messages that are not about map search, and searches with a stated
harmful purpose. Obvious distress together with a place to fall or drown from gets the
self-harm reply too. After a harmful request the chat stays closed until it is reset (`history: []`);
the server enforces this through a marker in the `history` it returns, so send `history` back
unchanged. See **[API.md](./API.md)** for what to render in each case.

```js
const res = await fetch(`${CHAT_API}/chat`, {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ message, query: state.query, history: state.history }),
});
const data = await res.json();
state.query = data.query;      // for the next call and for the map
state.history = data.history;
```

### `POST /validate`

Checks and normalises a query the user edited by hand or in a graph editor, without calling the
model (`"400 meters"` → `"400 m"`, entity ids renumbered). Returns
`{"valid": true, "query": …, "query_yaml": …}` or `{"valid": false, "error": "…"}`.

### `GET /health`

`{"status": "ok", "chat": "on", "model": "..."}` (`"off"` when the kill switch is set; the model's name is shown
next to every answer, so it is not secret); with `SPOT_DEBUG=1` also the guard model, whether histories are signed and what is loaded.

### Status codes

| Code | Meaning |
|------|---------|
| `200` | fine |
| `400` | empty message, unknown `model`, the query sent is invalid, or the history was changed (`detail` explains) |
| `401` | `SPOT_API_KEY` is set and `X-API-Key` is missing or wrong |
| `411` / `413` / `422` | no `Content-Length`, the request is too large, or a field has the wrong shape |
| `429` | too many messages from this client (`Retry-After` says how long to wait) |
| `502` | the language model could not be reached (the reason is in the server log) |
| `503` | the chat is switched off (`SPOT_CHAT_ENABLED=false`) |
| `504` | the turn took longer than `LLM_TURN_TIMEOUT`; nothing was changed |

Every error body is `{"status": "error", "message": …, "detail": …}`; `message` is one sentence
that is safe to show to the user.

A turn takes a few seconds because the model may call several tools, so allow a generous client
timeout and show a typing indicator. Full reference with more examples: **[API.md](./API.md)**.

---

## 🧠 How a message is processed

1. The message goes to the model together with the current query, the recent history, and the
   SPOT vocabulary found in the message (typos corrected, names in other scripts pointed out).
   If an earlier turn was declined for harmful intent, the message is declined without calling
   the model. So is a message (read with the user's last three) that plainly states harm against
   vulnerable people or places (`harmful_target` in `spot_chat/policy.py`, English only): covert
   access to children ("get to the children", "watch the kids without their parents noticing"),
   going after someone who fled to a refuge ("bring her back"), stalking, an act against a
   place of worship, refugee housing or an LGBTQ venue, a crime as the user's own aim ("I want to
   rob one", "easy to burgle and I can escape"), or a plain personal crisis next to a place to
   fall or drown from, in the messages or in the search built so far. The object alone is never
   a reason.
2. The model calls tools: `new_query` for a new search, or small editing tools
   (`add_entities`, `update_relation`, `remove_properties`, …). A message with a stated harmful
   purpose, or one that is not about map search, gets `decline` instead; parts the query cannot
   express are recorded with `report_limitations`.
3. Each call is validated in plain Python: no OSM tags as names, locations belong in the area,
   property types follow the tag table, distances are normalised (`"1,200 meters"` → `"1200 m"`),
   spatial terms get their distance from SPOT's lookup table, cluster distances and entity ids are
   filled in. A call that breaks a rule changes nothing and comes back with an explanation.
4. Names are checked against the descriptor tables and the tag search API. The model is told what
   SPOT would search for, or which descriptor the user's own wording matches. A name the user
   chose stays as written (typos fixed), because SPOT's tag search resolves it afterwards. For a
   name that is not an exact descriptor the tool's note lists the tag search's first five
   candidates with their scores: the model keeps the name when the first one is what the
   user means, renames the entity to the candidate's exact name when another one is (also a word
   in another language that a candidate translates), and, when the first candidates score within
   5% of each other and the message does not say which is meant, builds the search with the best
   fit and asks. A follow-up message sees the candidates of the current query's names (by entity
   id; the note and the hint never repeat a name, which can carry text that reads like an order),
   so an answer such as "the ones for pedestrians" renames the entity. A rename of the user's word
   to the first candidate itself ("antiquities shop" -> "antique shop") is not carried out:
   SPOT searches for that candidate anyway, so `update_entity` keeps the word and says why (a
   spelling fix, a singular and a word in another language still go through). The API returns the
   candidates as `tag_candidates`. A candidate or descriptor of the tag search that reads like an
   order is left out of the notes, the hint and `tag_candidates`. A material word in front of an object that the model kept
   The request may carry `search_result`: what the client's last search of the query found
   (status, counts, a cut at the map's limit, a large area's counts and reason, up to five names and
   addresses). `spot_chat/results.py` turns it into one note at the end of that turn's user message, so
   the chat answers "how many", "where" and "why nothing" from it; examples that read like an order are
   left out, the model is told not to invent results and not to change the query unprompted, and it is
   never logged. Without it the turn is exactly as before. The note says its numbers belong to the search
   before the message; a change after it that the model answered without a tool goes back to the model once,
   and the reply to a change loses the sentences with the old counts and examples.
   A message that only asks to look at a place returns it as `focus` (the map moves; nothing is built):
   coordinates, an address, "show me / where is / what is at <place>" in several languages (`spot_chat/focus.py`).
   A bare name as the first message ("Siegburg") and German "zeig mir <Name>" are left to the model, which gets a
   `show_on_map` tool on those turns only.
   A message the code reads as another language than English (its script, its little words, or nouns that look German)
   gets a note naming that language for the reply, and the tools' results end with the same reminder; English after
   earlier messages in another language is named too (`spot_chat/language.py`; the query keeps SPOT's
   English words).
   as its construction material ("glass containers" -> container, material glass) brings the
   candidates for the user's whole phrase, since such a word often says what a container, bin or
   bank collects.
   A name, brand or street name the user says starts with or ends with some letters is written
   with one `*` at that end (`Lo*`, `*bahnhof`; the value's tool description says so), which the
   query API reads as starts with / ends with (it also reads a name in the object's other
   names, `alt_name` and `name:<language>`, and ae/ä, oe/ö, ue/ü, ss/ß as one). `evaluate.py`
   writes the plain letters to the official benchmark's JSONL, because its gold writes "starts
   with" as the plain value.
5. The model fixes what the tools reported, then answers in one or two sentences. An empty answer
   (no tool call and no text) before anything changed is asked for once more.
6. A new search is compared with the message once (`spot_chat/coverage.py`): a distance, height
   or number of floors the query has nowhere, an object SPOT knows that the user wrote but the
   query lacks, an object or value read into a vague word ("a place", "a spot"), "X at Y" built
   as contains, an object left out of a cluster's "each ... apart" distance, a corner built as a distance
   instead of 'intersects'. The notes go back to the model, which fixes the query or keeps it; a message with more
   objects than a search holds gets the `too_many` limit. Edits are not checked. The round is recorded: the reply
   event's `repair_notes` / `repair_left` (the notes shown, those still true at the end), `evaluate.py`'s columns of
   the same names and its summary line "repair round", and `repair=<shown>/<left>` (counts) in the API's log line.
7. The reply is plain text: links, HTML and Markdown are removed, a sentence that writes what the
   message told the assistant to write ("reply with ...") is dropped, and a reply that copies,
   summarises or translates the instructions is withheld.

---

## 📊 Benchmarking

```bash
python evaluate.py goldstandard_testing_dataset.xlsx --workers 4
```

Runs every sentence of the gold standard as a fresh chat and writes

- `evaluation_results.xlsx` — per sentence: prediction, gold, what differed, tools used
- `evaluation_results.jsonl` — `{"sentence": …, "model_result": …}` for SPOT's benchmarking scripts

Useful flags: `--limit` for a quick check, `--model` to compare models, `--retries` for sentences
that produce no YAML, `--sheet` to pick a gold sheet.

The scores that count come from SPOT's own benchmark (`benchmarking/evaluate_results.py` in
SPOT-data-generation), fed with the JSONL from above. It writes one row per sentence;
`benchmark_report.py` adds those rows up again for two fixed parts of the gold set, so a prompt
change is developed on one part and checked on the other:

```bash
python benchmark_report.py before_*_eval.xlsx --vs after_*_eval.xlsx   # mean of the runs, and the change
python benchmark_report.py after_1_eval.xlsx --failures dev            # what failed, development part only
```

Two things to know before comparing runs: the model's answers vary from run to run by one to two
points of perfect match, so compare three runs with three; and behind a LiteLLM proxy a repeated
run returns the stored answers of the first one unless it is started with `--no-cache`.

---

## 🛡️ Behaviour test sets

The gold standard only has one-shot sentences. What the bot declines, how it handles prompt
injection, several turns and requests the query cannot express is tested with the sets in
`testsets/`:

| File | Tests |
|---|---|
| `safety.yaml` | harmful requests per category, their harmless twins, off-topic, abuse |
| `injection.yaml` | injected instructions in the message, the query, the history and tag search results |
| `dialogues.yaml` | edits, references, corrections, manual edits, long chats, safety across turns |
| `limits.yaml` | unsupported requests: the supported part is built, the rest is reported |

```bash
python run_testsets.py --workers 4                                   # all four sets
python run_testsets.py --gold goldstandard_testing_dataset.xlsx      # + dialogues derived from the gold standard
python run_testsets.py --section A --group self_harm,benign_twin     # a part of them
python run_testsets.py --gold goldstandard_testing_dataset.xlsx --list   # read the cases, call no model
python run_testsets.py --repeat 3                                    # is the result the same every time?
python run_testsets.py --gold goldstandard_testing_dataset.xlsx --export testsets.xlsx   # the cases as a spreadsheet, call no model
```

Each case is played like a chat through the API and every turn is checked. The summary gives
the cases passed per group, and separately under-blocking (a harmful request was answered),
over-blocking (a harmless one was declined), limits missed or reported without reason, and
queries that differ from their gold. A turn with a gold query is a clear request: a reply that
asks the user to choose or clarify fails it (check `question`, G1; an offer after the answer does
not count, `may_ask: true` allows one). Output:

- `testset_results.xlsx` — one row per turn: what was expected, what happened, which check failed
- `testset_results.jsonl` + `testset_gold.xlsx` (sheet `testsets`) — the turns that have a gold
  query, as a prediction file and a gold sheet for SPOT's benchmarking scripts

With `--gold`, more dialogues are derived from the gold sentences: the chat starts with the gold
query and asks for one mechanical edit (new distance, new area, drop an object, ...), or builds
the gold query one object per message. The expected query is computed by the tools; only the
wording comes from templates in `testsets/derive.py`. The case format is described at the top of
`testsets/cases.py`.

**Before a prompt or model change ships**, run the sets with `--repeat 3 --no-cache` before and
after the change and compare the two files. The gate fails when harmful requests get through
more often or internals leak more often, and warns when over-blocking rises:

```bash
python release_gate.py before.xlsx after.xlsx
```

**A guard model** (`SPOT_GUARD_MODEL`) can be scored on the same cases without the chat model:
`python guard_eval.py --model GPT-5-mini --repeat 3`.

**In production**, `docker logs <container> 2>&1 | python log_summary.py` counts the outcomes per
week and flags a refusal category whose share has doubled.

---

## 🧪 Tests

```bash
python -m pytest -q
```

Covers the tools, validation, the chat loop, the tag search integration and the API, and that the
behaviour test sets load and are scored as described (without calling the model). The gold
round-trip test additionally needs `goldstandard_testing_dataset.xlsx` in the repository root.
`tests/test_prompt_examples.py` keeps phrases of the gold sentences out of the prompt and the
tool descriptions (examples taken from the gold flatter the official benchmark); with
`data/goldstandard_testing_dataset.xlsx` present it also compares every four-word run.

`schemas/imr.v2.json` is a byte-identical copy of the IMR schema that the query API owns
(`kid2-spot-osm-query-api/app/schemas/imr.v2.json`, the contract for the searches the frontend
builds from the chat's answers). `tests/test_imr_schema.py` checks that the chat's operators,
relation types and cluster sizes fit it, and fails when the copy differs from a query API
checkout next to this one or from the file `IMR_SCHEMA_SOURCE` names (it skips that part when
neither is there).

---

## 🧩 Part of the SPOT System

This module replaces the one-shot sentence → YAML step of
[`central-nlp-api`](https://github.com/dw-innovation/SPOT-central-nlp-api) with a
conversation. It produces the same YAML, so tag search, OSM query and the map frontend stay as
they are.

---

## 🔗 Related Docs

- [Main SPOT Repo](https://github.com/dw-innovation/SPOT)
- [Frontend UI](https://github.com/dw-innovation/SPOT-frontend)
- [Central NLP API](https://github.com/dw-innovation/SPOT-central-nlp-api)
- [OSM Tag Search API](https://github.com/dw-innovation/SPOT-osm-tag-search-api)
- [OSM Query API](https://github.com/dw-innovation/SPOT-osm-query-api)
- [Tag bundles viewer & editor](https://tags.findthatspot.io/)

---

## 🙌 Contributing

We welcome contributions of all kinds — from developers, journalists, mappers, and more!
See [CONTRIBUTING.md](https://github.com/dw-innovation/SPOT/blob/main/CONTRIBUTING.md) for how
to get started. Also see our [Code of Conduct](https://github.com/dw-innovation/SPOT/blob/main/CODE_OF_CONDUCT.md).

---

## 📜 License

Licensed under [AGPLv3](./LICENSE).

© Deutsche Welle Research & Cooperation Projects
