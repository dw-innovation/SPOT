<img width="1280" height="200" alt="Github-Banner_spot" src="https://github.com/user-attachments/assets/bec5a984-2f1f-44e7-b50d-cc6354d823cd" />

# 🌍 SPOT: Natural Language Interface to OpenStreetMap

**Describe a place, get a map of matching locations.**  
SPOT is an open-source tool that lets you search the world using natural language. It turns user queries into geospatial searches over OpenStreetMap (OSM) data — with no code or tagging knowledge required.

[➡️ Try the Demo](https://www.findthatspot.io/)  
[📽️ Watch the Demo Video](https://github.com/dw-innovation/kid2-spot/assets/23077479/110e3ef0-6fc6-4458-907a-0af5fa377370)

---

## ✨ Key Features

- 🔎 Natural Language → Structured Geospatial Search
- 🧠 Fine-tuned open LLMs (Mistral, LLaMA3) interpret scene descriptions
- 🏷️ Semantic bundling of OSM tags using Elasticsearch
- 🗺️ Interactive map frontend (Next.js + Leaflet)
- 💾 Dockerized architecture with multiple composable modules
- 📚 Open source & published under **AGPLv3**

---

## 📝 OSM Tag Bundles – Check & Suggest

SPOT relies on a curated list of OSM tag bundles to interpret user queries correctly. If you notice a query doesn’t work as expected, it might be due to a missing or mismatched tag.

[📄 View the tag bundles list (CSV)](./SPOT_OSM-tag-bundles.csv)  
[💬 Submit a suggestion or correction → Pinned Issue](https://github.com/dw-innovation/kid2-spot/issues/12#issue-3606799099)

┈┈┈┈┈┈┈┈┈┈┈

[💻 Alternatively, you can use the Interactive Tag Viewer & Editor](https://tags.findthatspot.io/)

---

## 📦 Architecture Overview

SPOT is one repository: each part is a folder with its own README, its own dependencies and its full history (it
was a repository of its own until December 2026).

```
SPOT/
├── frontend/                          # Map-based UI (Next.js), and the website's server routes
├── apis/
│   ├── chatapi/                       # Chat-style query building (multi-turn, tool-based)
│   ├── kid2-spot-central-nlp-api/     # Orchestrates inference & pipeline (one-shot path)
│   ├── osmquery/                      # Queries the local OSM database
│   └── osmtagsearch/                  # Maps phrases to OSM tag bundles
├── data_and_training/
│   ├── datageneration/                # Synthetic data generation, the official benchmark
│   └── unsloth-training/              # LLM training pipeline
├── analytics/                         # Read-only analytics board over the website's MongoDB
├── editor/                            # Tag bundle viewer & editor (SvelteKit)
├── benchmark/                         # End-to-end benchmark, the monitor and the demo deployment
├── infra/osm2pgsql/                   # Imports OSM data into PostgreSQL
├── tools/monorepo/                    # The import of the old repositories (and their sync until archived)
└── docker-compose.yml                 # Orchestrates all services
```

---

## 🔧 Configuration

- See **[ENVIRONMENT.md](./ENVIRONMENT.md)** for service ports and module env variables.
- See **[SECURITY.md](../shared_docs/SECURITY.md)** for secrets handling best practices.

---

## 🚀 Quickstart

To clone and run the full project locally:

```bash
git clone https://github.com/dw-innovation/SPOT.git
cd SPOT
docker compose up
```

> Note: Make sure Docker has enough memory and disk space. You may need to configure `.env` files (see each folder's README).

---

## 📚 Publications

- **ACL 2025 Demo Paper**: [aclanthology.org/2025.acl-demo.8](https://aclanthology.org/2025.acl-demo.8)
- **OSM Science 2023**: [arXiv](https://arxiv.org/abs/2311.08093)

---

## 🧠 The parts and how to run each

| Folder                              | What it is                                      | Run it (in the folder; details in its README)                   |
|-------------------------------------|-------------------------------------------------|-----------------------------------------------------------------|
| `frontend`                          | Map UI (Next.js) and the website's API routes   | `pnpm install && pnpm dev` (Node from `.nvmrc`)                  |
| `apis/chatapi`                      | Multi-turn chat that builds the query           | `docker compose up --build`, or `uvicorn api:app --reload`       |
| `apis/kid2-spot-central-nlp-api`    | Converts NL → YAML → OSM tags                   | `docker build -t spot_central_api .` then `docker run --env-file .env -p 80:8080 spot_central_api` |
| `apis/osmtagsearch`                 | Maps phrases to OSM tag bundles (Elasticsearch) | `docker build -t op_semantic_engine .` then `docker run -v $(pwd)/model:/app/model --env-file .env -p 80:8080 op_semantic_engine` |
| `apis/osmquery`                     | Executes the spatial query on the OSM database  | `docker build -t osmapi .` then `docker run --env-file .env -p 5000:5000 osmapi` |
| `data_and_training/datageneration`  | Synthetic YAML/sentence generator, benchmarking | the shell scripts in `scripts/`                                  |
| `data_and_training/unsloth-training`| Training script for open LLMs                   | `scripts/train_unsloth.sh`                                       |
| `analytics`                         | Analytics board (Next.js, reads MongoDB)        | `pnpm install && pnpm dev`                                       |
| `editor`                            | Tag bundle viewer & editor (SvelteKit)          | `pnpm install && pnpm dev`                                       |
| `benchmark`                         | End-to-end benchmark and monitor                | `./bench offline` (no LLM), `./bench quick` (starts the stack)   |
| `infra/osm2pgsql`                   | OSM → PostgreSQL import image                   | `docker build -t osm2pgsql .` then `docker run osm2pgsql`        |

Each part keeps its own dependencies; there is no shared environment at the root. The CI workflows are in
`.github/workflows/<folder>-<name>.yml` and run only for changes in their folder.

-------------------------|-------------------------------------------------------|
| `frontend`              | Map UI (Leaflet + Next.js)                            |
| `central-nlp-api`       | Converts NL → YAML → OSM tags                         |
| `osm-tag-search-api`    | Maps phrases to OSM tag bundles (Elasticsearch)       |
| `osm-query-api`         | Executes spatial query on local OSM DB                |
| `datageneration`        | Synthetic YAML/sentence generator for training        |
| `unsloth-training`      | Training script for open LLMs                         |

Each module has its own README file. You can also run each independently for debugging.

---

## 🎥 Demo Video

[![Watch the demo](https://img.youtube.com/vi/N-A/0.jpg)](https://github.com/dw-innovation/kid2-spot/assets/23077479/110e3ef0-6fc6-4458-907a-0af5fa377370)

---

## 🧑‍💻 Contributing

We welcome contributors from all backgrounds – developers, mappers, researchers, journalists!

Ways to help:
- Improve tag bundles or suggest new ones
- Help with frontend or UX design
- Add tests or documentation
- Improve prompts or training data

Please see [CONTRIBUTING.md](../shared_docs/CONTRIBUTING.md) to get started.

---

## 🔗 Related Docs

- [Frontend UI](./frontend/README.md)
- [Chat API](./apis/chatapi/README.md)
- [Central NLP API](./apis/kid2-spot-central-nlp-api/README.md)
- [OSM Tag Search API](./apis/osmtagsearch/README.md)
- [OSM Query API](./apis/osmquery/README.md)
- [SPOT Datageneration](./data_and_training/datageneration/README.md)
- [Unsloth Training Script](./data_and_training/unsloth-training/README.md)
- [Benchmark](./benchmark/README.md)
- [The mobile app (its own repository)](https://github.com/dw-innovation/SPOT-mobile)

---

## 🛡 License

Everything in this repository is licensed under the **GNU AGPLv3** (see [LICENSE](LICENSE)), unless a file or folder says otherwise.  
If you improve SPOT, please share your changes with the community.

Third-party material that keeps its own licence:

- `benchmark/deploy/gate/inter-latin.woff2`: the Inter font, SIL Open Font License 1.1, copyright The Inter Project Authors; the licence text is in [`benchmark/deploy/gate/OFL-Inter.txt`](benchmark/deploy/gate/OFL-Inter.txt). This is the one file that is not AGPLv3.
- `data_and_training/datageneration/datageneration/data/countries+states+cities.json` (and the copy under `tests/data/`): a list of countries, states and cities that comes from the open countries-states-cities database (github.com/dr5hn/countries-states-cities-database), which is published under the Open Database License (ODbL 1.0), not AGPLv3.
- `analytics/public/*.svg` (file, globe, next, vercel, window): the default files of the Next.js project template (MIT licence); the Next.js and Vercel logos are trademarks of Vercel. They are not used by the app.

© Deutsche Welle Research & Cooperation Projects · [AGPLv3 License](LICENSE)
