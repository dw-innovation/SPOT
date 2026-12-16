<img width="1280" height="200" alt="Github-Banner_spot" src="https://github.com/user-attachments/assets/bec5a984-2f1f-44e7-b50d-cc6354d823cd" />

# 🏷️ SPOT OSM Tag Search API

This repository contains the **semantic tag search engine** for the SPOT system.  
It maps natural language descriptors to relevant **OSM tag bundles**, using a hybrid search system powered by **Elasticsearch** and **sentence transformers**.

---

## 🚀 Quickstart

### Start the service

```bash
cp .env.example .env          # every setting has a default; edit what differs
docker build -t op_semantic_engine:latest .
docker run -dit -v $(pwd)/model:/app/model -p 8080:8080 --env-file .env op_semantic_engine:latest
```

The service listens on `PORT` (default 8080) inside the container. `GET /health` answers 200 once
Elasticsearch and the model are there, 503 otherwise.

### The tag list (the bundle sheet) and the index file

`datasets/SPOT_OSM-tag-bundles.csv` is **the one tag list of SPOT**: one row per bundle, `index` (the
bundle id, a UUID), `descriptors` (`pub|bar|tavern`), `area/point`, `core/prop` and `tags`
(`amenity=bar, amenity=pub`; `AND` joins tags that must all hold, `|` gives alternatives, `=`, `>`
or `~` is the operator). Every other copy is made from it: the index file here, the umbrella
repository's `SPOT_OSM-tag-bundles.csv` and the chat's table (generated, with a drift check), and
the tag editor reads it from this service (`GET /bundles`). `datasets/imr-tag-search-indices.jsonl`
is made from it, one row per descriptor with the bundle id as `cluster_id`, so search hits name the
list's own bundles. Never edit the index file by hand.

#### How to edit the tag list

1. Change `datasets/SPOT_OSM-tag-bundles.csv` on a branch: in a text editor or GitHub's web editor
   (a new bundle gets a new id: `python -c "import uuid; print(uuid.uuid4())"`), or in Excel:

   ```bash
   python -m app.search_engine.bundle_sheet --to-xlsx tag-list.xlsx     # the list as an Excel file
   # edit tag-list.xlsx (keep the five columns; other columns are left out), then
   python -m app.search_engine.bundle_sheet --from-xlsx tag-list.xlsx   # back into the CSV (needs openpyxl)
   ```

   Excel never goes into the repository: the CSV does, so the pull request shows the rows that
   changed and nothing else (the rows keep their order; an Excel round trip without edits gives
   the same file).
2. Make the index file again and check: `python -m app.search_engine.bundle_sheet`
   (`--check` writes nothing and exits 1 on a problem).
3. Open a pull request with both files. Its checks (`.github/workflows/tests.yml`) name every
   problem by its row, also as a note on that line of the diff: the five columns in their order;
   an id on every row, a UUID, used once; no empty row and no row without descriptors; a
   descriptor in one bundle only; every bundle with tags, each tag with an operator, a key and a
   value; `area/point` empty, `point`, `area` or `area/point`, `core/prop` empty, `core`, `prop` or
   `core/prop`; the file in its standard form (UTF-8, `\n` line ends, quotes only where needed:
   `--tidy` rewrites it); and the index file not stale. The run's summary lists the bundles the
   pull request adds, removes or alters (`--changes <old list>` prints the same locally).
4. After the merge: reindex (below), and make the copies again (umbrella: `python3
   scripts/tag_list.py`; chat: `python3 scripts/tag_list.py` in its repository).

```bash
python -m app.search_engine.bundle_sheet            # check the list, write the index file
python -m app.search_engine.bundle_sheet --check    # write nothing; exit 1 on a problem or a stale index file
python -m app.search_engine.bundle_sheet --changes <old list.csv>   # what changed, bundle by bundle
python -m app.search_engine.bundle_sheet --sheet <other sheet .csv or .xlsx> --out <file.jsonl>
```

Another sheet given with `--sheet` (an older team sheet) is converted leniently: rows without
descriptors are skipped; a missing or repeated bundle id, a descriptor in two bundles, or a bundle
without tags still stops it (`--strict` holds it to all the checks).

### Indexing

To index the bundles of `datasets/imr-tag-search-indices.jsonl`, execute the following command.

```bash
bash scripts/index_manual_mapping.sh        # the bundles (MANUAL_MAPPING, manual_mapping_v5)
python -m app.search_engine.index_colors    # the colours (COLOR_MAPPING, color_mappings)
```

Each run fills a new index named `<name>-<UTC time>` (e.g. `manual_mapping_v5-20261127093000`),
checks that every document went in, and then points the alias `<name>`, which the service
searches, at it in one atomic step. The search keeps answering from the old index the whole
time; when a run fails, the new index is deleted and nothing changes. Every document has a
fixed id, so nothing is duplicated. An index that still has the alias's own name (filled before
this way of indexing) is replaced in the same atomic step. The version before stays (`--keep 2`,
the default) for a rollback:

```bash
curl -X POST "[HOST]:9200/_aliases" -H 'Content-Type: application/json' -d '{"actions": [
  {"add": {"index": "manual_mapping_v5-<previous time>", "alias": "manual_mapping_v5"}},
  {"remove": {"index": "manual_mapping_v5-<current time>", "alias": "manual_mapping_v5"}}]}'
curl "[HOST]:9200/_cat/aliases/manual_mapping_v5?v"     # which version is live
```

To validate indexing, run the following command by changing the index_name and synonyms values accordingly:

```bash
python -m tests.validation.index_validation \
--index_name manual_mapping_v4 \
--synonyms datasets/imr-tag-search-indices.jsonl \
--validate singular
```

To check osm tags whether they are correctly defined.

```bash
python -m tests.validation.osm_tag_validation \
--input_file datasets/imr-tag-search-indices.jsonl >> incorrectly_defined_osm_tags.txt
```

### Checking Duplicates

It is important that tag-imr file should not contain duplicate entries. Run the following code to check the duplicates:

```bash
python -m tests.validation.check_duplicates \
--input_file datasets/imr-tag-search-indices.jsonl \
--output_file duplicates.txt
```

If duplicates.txt is not empty, contact with the data providers at the team.

A sample `docker-compose.yml` with an embedded Elasticsearch service is provided in this repo for local development.

---

## ⚙️ Environment Variables

All are read once at start by `app/search_engine/settings.py`; each has a default, and a value
that cannot be read stops the start with a message naming the variable.

| Variable | Default | Description |
|----------|---------|-------------|
| `SEARCH_ENGINE_HOST` | `http://localhost:9200` | Elasticsearch URL (`ELASTICSEARCH_URL` is read when this is unset). |
| `MANUAL_MAPPING` | `manual_mapping_v5` | Index (or alias) of the tag bundles. |
| `COLOR_MAPPING` | `color_mappings` | Index (or alias) of the colours. |
| `SEARCH_FUSION_WEIGHT` | `0.2` | How the keyword match (BM25) and the meaning (the cosine of the embeddings) combine (the fused search): per bundle, `w * (its best BM25 / the word's best BM25) + (1 - w) * (its best cosine)`, a score from 0 to 1, each bundle once, ties to the higher cosine; this is `w`. See "How a word is scored". |
| `SEARCH_NO_MATCH` | `0.425` | A bundle scoring below it is no match, so an invented word answers `[]`; `0` turns it off. Calibrated for the default model; `0.51` for the multilingual one. |
| `SENT_TRANSFORMER` | `sentence-transformers/all-mpnet-base-v2` | Sentence transformer, a Hugging Face name or a local folder (e.g. `/app/model/all-mpnet-base-v2`); it must give 768 numbers per text, as `es_configs/manual_mapping/mappings.json` expects. |
| `HEALTH_TIMEOUT_SECONDS` | `5` | Deadline of each `/health` check. |
| `PORT` | `8080` | Port inside the container (the Dockerfile's command reads it). |

Service token and Elasticsearch sign-in (read where they are used, not by `settings.py`'s defaults table):

| Variable | Default | Description |
|----------|---------|-------------|
| `SERVICE_TOKEN_SECRET` | none | **Secret**, at least 16 characters, shared by the SPOT services. Every route but `/health` needs `Authorization: Bearer <service token>` signed with it; the service does not start without it. `python app/service_auth.py mint --sub monitor --scope monitor --days 90` makes a read-only token for a monitor. |
| `SERVICE_AUTH` | on | `off` switches the token check off (local development only). |
| `SEARCH_ENGINE_USER` / `SEARCH_ENGINE_PASSWORD` | `elastic` / none | Sign-in to Elasticsearch, which runs with security on. No password means no sign-in. |
| `BUNDLE_LIST` | the repository's `datasets/SPOT_OSM-tag-bundles.csv` (`/app/datasets/…` in the image) | The tag list `GET /bundles` serves; read again when the file changes. |

> **Note:** Put them in `.env` (see `.env.example`) or in the container's environment.

### How a word is scored

The index holds one document per descriptor (its name, its embedding, its bundle). One
`msearch` sends three searches: BM25 on the name (top 200),
the cosine of the same hits, and the exact cosine of every descriptor (top 100; a script score,
since the index holds about 10,000 vectors). Each bundle takes its best BM25 and its best cosine,
and scores `0.2 * BM25 / the word's best BM25 + 0.8 * cosine`; the bundle answers with its best
descriptor. Measured on the bundle lab's retrieval test with the 932-bundle list (hit@1, before ->
after): phrases users wrote 0.762 -> 0.778 (held-out 0.734 -> 0.762), iD preset terms 0.439 ->
0.483, every descriptor still finds its own bundle. A word below `SEARCH_NO_MATCH` is no match:
the 0.425 keeps 99% of the right first answers and drops about three quarters of invented words.

**The multilingual model.** `SENT_TRANSFORMER=sentence-transformers/paraphrase-multilingual-mpnet-base-v2`
(768 numbers too, so the mapping stays) with `SEARCH_NO_MATCH=0.51`, then fill the index again with
that model: non-English words users wrote find their bundle first 0.15 -> 0.45 of the time, English a
little less often (0.778 -> 0.766). The index records the model it was filled with (`_meta`), and
`/health` is a 503 naming the mismatch when the service runs another one.

**The analyzer** stays: putting the word splitter first, or adding the word pairs written
together ("street light" / "streetlight") as a second field, changed nothing measurable on the same
test (the meaning already joins such pairs), so the index is not rebuilt for it.

---

## 🔎 Endpoints

- `GET /search_osm_tag_v2?word=<text>&limit=<1–50, default 1>`: the best bundles for a word, each
  with `imr`, `cluster_id` (the bundle id), `name`, `score` and `descriptors`. A blank word is no
  match (`[]`); a word over 200 characters or a limit outside 1–50 is a 422.
- `GET /bundles`: the whole tag list, read-only: `version` (the first 16 hex digits of the list
  file's sha256, also the `ETag`; `If-None-Match` with it gives a 304), `count` and `bundles`, each
  with `id`, `name` (its first descriptor), `descriptors`, `tags` (as the list writes them), `imr`
  (the filters a search hit carries), `area_point`, `core_prop` and `row` (its line in the list).
  `GET /bundles/<id>`: one bundle (404 `bundleNotFound`). A list that fails its checks is a 503
  `bundleListUnavailable`, never a partial list.
- `GET /color_mapping?color=<text>`: the OSM values of a colour, or `null`.
- `GET /health`: 200 when Elasticsearch and the model answer and the index was filled with the
  running model, else 503.

Every route but `/health` needs the service token (a `monitor` token too: every route only
reads). Errors are JSON: `{"status": "error", "errorType": "invalidInput" | "searchUnavailable" |
"bundleListUnavailable" | "bundleNotFound" | "internalError", "message": "<errorType>: …"}` (422,
503, 404, 500). The log names the hits and their
scores for each search; the word itself is logged only at DEBUG level.

## 🔑 Features

- Maps arbitrary text descriptions (e.g. "train tracks", "brown bench") to structured OSM tag bundles
- Uses **hybrid search**: BM25 + SBERT semantic search
- Provides APIs for:
  - Descriptor → tag bundle lookup
  - Color name → tag bundle matching
  - Static mapping override (manual bundle files)

---

## 🧩 Part of the SPOT System

This module is called by:
- [`central-nlp-api`](https://github.com/dw-innovation/kid2-spot-central-nlp-api) — to enrich user queries with actual OSM-compatible tags

It serves as the "semantic bridge" between human language and the OSM tag system.

---

## 🔗 Related Docs

- [Main SPOT Repo](https://github.com/dw-innovation/kid2-spot)
- [Central NLP API](https://github.com/dw-innovation/kid2-spot-central-nlp-api)

---

## 🙌 Contributing

We welcome contributions of all kinds — from developers, journalists, mappers, and more!  
See [CONTRIBUTING.md](https://github.com/dw-innovation/kid2-spot/blob/main/CONTRIBUTING.md) for how to get started.
Also see our [Code of Conduct](https://github.com/dw-innovation/kid2-spot/blob/main/CODE_OF_CONDUCT.md).

---

## 📜 License

Licensed under [AGPLv3](../LICENSE).
