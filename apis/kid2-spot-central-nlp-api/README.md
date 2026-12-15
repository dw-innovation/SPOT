<img width="1280" height="200" alt="Github-Banner_spot" src="https://github.com/user-attachments/assets/bec5a984-2f1f-44e7-b50d-cc6354d823cd" />

# 🧠 SPOT Central NLP API

This repository contains the **central orchestration layer** of the SPOT system.  
It transforms user queries from natural language into structured **SPOT YAML**, enriches them with **OSM tag bundles**, and routes requests through the appropriate AI models and APIs.

This service is the core of the SPOT pipeline, managing LLM inference, tag search, and query execution.

---

## 🚀 Quickstart

Build the docker container:

```bash
docker build -t spot_central_api:latest . 
```

Then run it:

```bash
docker run -p 80:8080 --env-file .env spot_central_api:latest
```

---

## ⚙️ Environment Variables

Below are the most relevant environment variables used in this module. For full configuration, see `.env.example`.

### 🔄 Runtime / OSM Database

| Variable | Description |
|----------|-------------|
| `DATABASE_NAME` | Name of the OSM database (used by downstream query engine). |
| `TABLE_VIEW` | Target table/view within the OSM DB. |
| `DATABASE_USER` | Username for the OSM DB. |
| `DATABASE_PASSWORD` | **Secret**: Password for OSM DB. |
| `DATABASE_HOST` | Hostname of the OSM DB server. |
| `DATABASE_PORT` | Port for the DB connection. |
| `MAX_AREA` | Max allowed search area. |
| `TIMEOUT` | Max response time for downstream query. |
| `JWT_SECRET` | **Secret**: Used for authentication. |

### 🔍 OSM Tag Search (Elasticsearch)

| Variable | Description |
|----------|-------------|
| `OSM_KG` | Path or endpoint for the OSM knowledge graph. |
| `SEARCH_ENGINE_HOST` | Host URL of the Elasticsearch instance. |
| `SEARCH_ENGINE_INDEX` | Index name used for tag bundle search. |
| `SENT_TRANSFORMER` | Sentence transformer model used for semantic search. |
| `MANUAL_MAPPING` | Path to static mapping file for OSM bundles. |
| `SEARCH_CONFIDENCE` | Threshold for semantic search match. |
| `COLOR_MAPPING` | Path to color bundle mapping definitions. |

### 🤖 LLM & Orchestration

| Variable | Description |
|----------|-------------|
| `T5_ENDPOINT` | Endpoint for T5-based parser (legacy). |
| `CHATGPT_ENDPOINT` | Endpoint for GPT model (optional fallback). |
| `HF_LLAMA_ENDPOINT_PROD` | HuggingFace endpoint for production inference. |
| `HF_LLAMA_ENDPOINT_DEV` | HuggingFace endpoint for development inference. |
| `HF_ACCESS_TOKEN` | **Secret**: Token for HuggingFace API access. |
| `PROMPT_FILE` | Path to prompt template file. |
| `PROMPT_FILE_DEV` | Development version of prompt template. |
| `SEARCH_ENDPOINT` | URL for semantic search API. |
| `COLOR_BUNDLE_SEARCH` | API endpoint for color-matching queries. |

### 🗂️ Persistence (MongoDB)

| Variable | Description |
|----------|-------------|
| `MONGO_URI` | **Secret**: MongoDB connection URI. |
| `MONGO_DB_NAME` | Name of the MongoDB database. |
| `MONGO_COLLECTION_NAME` | Name of the collection for saving sessions/results. |

> **🔒 Security Note:** Never commit real secrets. Always use `.env.example` and avoid pushing sensitive values to version control.

The prompt is part of the image: deploy a prompt change by building a new image, not by
editing a file on the server. Its examples are invented, never taken from a benchmark's gold
sentences (they would flatter the score): `tests/test_prompt_examples.py` keeps the old ones out
and, with `GOLD_FILE=<official gold .xlsx>` and `E2E_CASES=<kid2-spot-benchmark e2e/gold/cases.jsonl>`,
fails on any four-word run the prompt shares with a gold sentence.

Every request leaves one record, the refused ones too (an unknown model, an IMR that does not
fit the schema, a failure after the retries), with `requestId` = the caller's `X-Request-ID`
(the frontend's error and request records carry the same id). A day without records means the
logging stopped (as from 1 June to 11 August 2026): `python scripts/log_check.py [--days 7] [--min
1]` counts the records per UTC day of the last full days and exits with 1 when one has fewer
than `--min`; it reads only, with the same `MONGO_*` settings (`--collection requests` checks
the frontend's request log).

---

## 🔑 Features

- Converts unstructured text into structured YAML-based SPOT queries
- Orchestrates inference using a given LLM endpoint (e.g. Huggingface)
- Enriches YAML with semantic OSM tag bundles via Elasticsearch
- Stores and retrieves sessions from MongoDB
- Validates, filters, and forwards queries to downstream APIs
- Reports dependency health at `/health` for uptime monitoring

---

## 🩺 Health Endpoint

`GET /health` reports whether the service can actually do its job, checking the
dependencies a transformation needs — **without performing any inference**, so
it is cheap enough to poll continuously.

```bash
curl -s https://kid2spotnlpapi.lab-dw.com/health | jq
```

```json
{
  "status": "ok",
  "timestamp": "2026-09-30T09:12:44+0000",
  "durationMs": 128,
  "model": "GPT-oss-120b",
  "checks": {
    "tagSearch": { "ok": true, "latencyMs": 41, "critical": true,
                   "detail": "tag lookup ok (implies Elasticsearch is answering)" },
    "llmHub":    { "ok": true, "latencyMs": 87, "critical": true,
                   "detail": "reachable, credentials accepted (no inference performed)" },
    "mongodb":   { "ok": true, "latencyMs": 12, "critical": false, "detail": "ping ok" }
  }
}
```

Returns **200** while every *critical* dependency answers and **503** otherwise,
so an uptime check needs no body parsing.

MongoDB is deliberately **not** critical: it is only used to log inference
results, and `log_to_mongodb` already swallows its failures, so an outage there
cannot break a transformation. It is reported under `warnings` instead, so a
logging problem is visible without taking a working service out of rotation.

Why this exists: `/docs` proves only that the process is serving. During the
Elasticsearch outage this API stayed up and answered invalid input instantly
while every real request hung, so `/docs` looked healthy throughout. `/health`
exercises the tag search, which is the call that was failing.

| Variable | Description |
|----------|-------------|
| `MAX_RETRIES` / `REQUEST_BUDGET_SECONDS` | Fail fast: the model is asked at most `MAX_RETRIES` times (default 3, waits 1 s and 2 s) and only until it has answered: once it has, a conversion error is answered at once (it was retried 10 times, about 8.5 minutes). The whole request stops after `REQUEST_BUDGET_SECONDS` (default 45, above 0), below the frontend's 50 s abort; a budget that runs out while the answer is converted is a 504 `conversionTimeout`. `LLMHUB_TIMEOUT_SECONDS` (default 40) is one hub call, `TAG_SEARCH_TIMEOUT_SECONDS` (default 10) one tag lookup. A tag search that fails, is slow, is not JSON or has no `SEARCH_ENDPOINT` is a 503 `tagSearchUnavailable`, not a 502. `LOG_WAIT_SECONDS` (default 0.25): the answer waits at most this long for its record, which is written in the background. |
| `HEALTH_TIMEOUT_SECONDS` | Per-check deadline, default `5`. A health check that can hang is worse than none. |

---

## 🧩 Part of the SPOT System

This module communicates with:
- [`osm-tag-search-api`](https://github.com/dw-innovation/kid2-spot-osm-tag-search-api) — for finding matching OSM tags
- [`osm-query-api`](https://github.com/dw-innovation/kid2-spot-osm-query-api) — to execute geospatial database queries
- [`frontend`](https://github.com/dw-innovation/kid2-spot-frontend) — the user-facing UI

---

## 🔗 Related Docs

- [Main SPOT Repo](https://github.com/dw-innovation/kid2-spot)
- [Frontend UI](https://github.com/dw-innovation/kid2-spot-frontend)
- [OSM Tag Search API](https://github.com/dw-innovation/kid2-spot-osm-tag-search-api)
- [OSM Query API](https://github.com/dw-innovation/kid2-spot-osm-query-api)

---

## 🙌 Contributing

We welcome contributions of all kinds — from developers, journalists, mappers, and more!  
See [CONTRIBUTING.md](https://github.com/dw-innovation/kid2-spot/blob/main/CONTRIBUTING.md) for how to get started.
Also see our [Code of Conduct](https://github.com/dw-innovation/kid2-spot/blob/main/CODE_OF_CONDUCT.md).

---

## 📜 License

Licensed under [AGPLv3](../LICENSE).
