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

What this service reads; `.env.example` has them all. (The query API and the tag search have
their own variables.)

### 🤖 LLM hub and prompt

| Variable | Description |
|----------|-------------|
| `LLMHUB_ENDPOINT` | The LLM hub's OpenAI-compatible base URL. |
| `LLMHUB_KEY` | **Secret**: the hub's API key. |
| `LLMHUB_MODEL` | The model the hub runs (production: `GPT-oss-120b`); logged as `modelId`. |
| `LLMHUB_NO_CACHE` | `1` asks the LLM hub (a LiteLLM proxy) for a fresh answer instead of a cached one; for test runs, off by default. |
| `PROMPT_FILE` | Optional. Unset, the prompt that ships with the code is used (`data/prompt.txt`, `/app/data/prompt.txt` in the image). Its sha256 is logged at start, shown by `/health` and kept in every log record as `promptSha256`. |
| `MAX_RETRIES` | Attempts per request, default `3`; a whole number from 1 (one attempt), `0` or junk stops the start. A hub answer 400-499 (except 408 and 429) is not retried. |
| `SERVICE_TOKEN_SECRET` | **Secret**, at least 16 characters, shared by the SPOT services. Every route but `/health` needs `Authorization: Bearer <service token>` signed with it; the service does not start without it. It also sends a token of its own to the tag search. `python app/service_auth.py mint --sub monitor --scope monitor --days 90` makes a read-only token for a monitor. |
| `SERVICE_AUTH` | `on` (default) or `off` (local development only). |
| `MAX_SENTENCE_CHARS` | Longest sentence read, default `2000`; a longer one is a 400 `invalidInput`, as is a `model`, `username` or `environment` of more than 128 characters. A `model` other than `llmhub` is a 400 `unknownModel`. |
| `LOG_FILE` | The debug log file (every model answer), default `llmhub_inference.log`; empty switches it off. It is cut every day and when a file would pass an eighth of the limit, so the files together stay within `LOG_DISK_LIMIT`. |
| `LOG_DISK_LIMIT` | The disk limit of every store that keeps records, here the debug log (all its files together) and the Mongo collection of request records, each by itself: a share of the disk (`5%`, the default) or a size (`5GB`, `500MB`). Records have no expiry; when a store reaches its limit the oldest are deleted first (records by `createdAt`, in batches, those without it first, `python scripts/backfill_created_at.py [--apply]` fills `createdAt` from `timestamp` on older records; log files by age) and the newest stay, so a new record is always stored and a write never waits for the cap or fails because of it. The records are measured as MongoDB's data size (`collStats.size`) after writes, at most every `LOG_PRUNE_INTERVAL_SECONDS` (default 30). Zero, negative or junk stops the start. `/health` lists the store's size, limit and share used. The same name is used by the frontend. |
| `NLP_RECORD_TEXT` | What a request record (and the debug log) keeps of what the user typed: `consent` (default) the sentence, the model's answer and the search only when the request carries `X-Spot-Log-Consent: yes` (the frontend sends the user's answer; no header = no), otherwise no text (status, error type, model, user id, request id, attempts, `sentenceChars`); `never`; `always` (everyone: the local stack only). Every record carries `consent`. |

### 🔍 Tag search

| Variable | Description |
|----------|-------------|
| `SEARCH_ENDPOINT` | The tag search's `/search_osm_tag_v2`. |
| `COLOR_BUNDLE_SEARCH` | The tag search's `/color_mapping`. |
| `TAG_SEARCH_VERIFY_TLS` | Default `true`: the tag search's TLS certificate is checked. `false` only for a tag search with a certificate of its own making. All lookups of a request run at the same time over one shared connection pool. |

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

The body also names the system prompt this instance answers with: `"prompt": {"file": ...,
"sha256": ...}`.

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
