<img width="1280" height="200" alt="Github-Banner_spot" src="https://github.com/user-attachments/assets/bec5a984-2f1f-44e7-b50d-cc6354d823cd" />

# 🖥️ SPOT Frontend

This repository contains the **interactive map UI** for the SPOT system.  
It allows users to enter natural language queries, see results visualized on a Leaflet map, and explore location matches with external map integrations.

---

## 🚀 Quickstart

### Installation

This project uses **pnpm** (pinned via `packageManager`) and the Node version in
`.nvmrc`. Clone the repository, then:

```bash
nvm use
pnpm install
```

### Usage

```bash
pnpm dev        # start the dev server
pnpm build      # production build
pnpm typecheck  # next typegen + tsc --noEmit
pnpm lint       # eslint . (use lint:fix to autofix)
pnpm test       # unit tests (vitest)
```

`predev` and `prebuild` copy the maplibre worker into `public/maplibre/`; see
[scripts/copy-maplibre-worker.mjs](scripts/copy-maplibre-worker.mjs) for why.

### Known lint debt

`pnpm lint` is green: it reports **0 errors** and ~83 warnings. The warnings are
pre-existing issues that were invisible while linting was broken, kept visible
rather than silenced so CI can fail on *new* problems. Worth working off:

| Count | Rule | Note |
| ----: | ---- | ---- |
| 27 | `@typescript-eslint/no-explicit-any` | mostly store interfaces and API payload types |
| 20 | `react-hooks/*` (`set-state-in-effect`, `refs`, `purity`, `use-memo`, `immutability`) | correctness rules from the React Compiler ruleset; some may be real re-render bugs |
| 15 | `@typescript-eslint/no-unused-vars` | |
| 12 | `react-hooks/exhaustive-deps` | |

Fixing a category should also promote its rule back to `error` in
[eslint.config.mjs](eslint.config.mjs).

---

## ⚙️ Environment Variables

Copy `.env.example` to `.env.local` and fill it in, or pull the real values with
`vercel env pull .env.local`.

### Backend services

| Variable | Description |
|----------|-------------|
| `NLP_API` | Base URL of the [Central NLP API](https://github.com/dw-innovation/kid2-spot-central-nlp-api) (sentence → IMR). |
| `NLP_MODEL` | Model key sent to the NLP API (default `llmhub`, the only one it has; `t5` is gone and answered with a 400). |
| `SPOT_CHAT_API` | Optional base URL of the [SPOT Chat API](https://github.com/dw-innovation/kid2-spot-chat). When set, it replaces `NLP_API` for sentence → query. |
| `SERVICE_TOKEN_SECRET` | **Secret**, 16 characters or more, the same as the NLP, chat, tag search and query APIs have. Every call from this app's server to them carries a short-lived token signed with it (`src/lib/serviceToken.server.ts`); the user's session token is no longer forwarded. |
| `SERVICE_AUTH` | `on` (default) or `off`: send no token (local development against services that run with `SERVICE_AUTH=off`). |
| `SPOT_CHAT_API_KEY` | The older `X-API-Key` for the SPOT Chat API; sent next to the token when set, no longer needed. |
| `SPOT_TAG_SEARCH_URL` | Tag search used to turn the chat API's entity names into OSM filters (default `https://tags.findthatspot.io/api/search`). |
| `OSM_API` | Base URL of the [OSM Query API](https://github.com/dw-innovation/kid2-spot-osm-query-api) (run/validate a Spot query). |
| `ENVIRONMENT` | Runtime environment forwarded to the NLP API (`development`, `production`). |
| `MONGODB_URI` | MongoDB connection string for saved sessions and error reports. |
| `MONGODB_DBNAME` | MongoDB database name. |
| `MONGODB_MAX_POOL_SIZE` | Connections of the one shared MongoDB client per server instance (default 10). |
| `ERROR_RECORD_TTL_DAYS` | Days an error record (`errors`) is kept; MongoDB deletes it after that (a TTL index on `date`). Unset = kept, as before (a decision for the team). A changed value is applied at the next start. |
| `SESSION_TTL_DAYS` | Days a share link (a saved session in `sessions`) works: 30 by default, `keep` keeps them without expiry. A session stores its owner's pseudonymous id; an error no longer makes one. A session body is at most 1 MB. |
| `REQUEST_LOG` | One record per sentence turned into a search, both paths, in `requests`: `consent` (default: the prompt and the search for users who agreed that what they type is stored, no text for the others), `meta` (never any text: time, path, status, error type, duration, request id, user id, prompt length), `full` (text for everyone, agreed or not: **the local stack only**), `off`. Every record carries `consent` and `consentVersion`; error records (`errors`) keep the prompt and the search by the same rule. |
| `REQUEST_LOG_TTL_DAYS` | Optional extra: days a request record is kept; unset = no expiry. A zero, negative or junk value of this, `ERROR_RECORD_TTL_DAYS`, `SESSION_TTL_DAYS`, `UPSTREAM_TIMEOUT_MS`, `TAG_SEARCH_TIMEOUT_MS`, `MONGODB_SERVER_SELECTION_TIMEOUT_MS` or `MONGODB_MAX_POOL_SIZE` stops the start with a message naming it. Unsetting one of the three day settings (or `SESSION_TTL_DAYS=keep`) drops the expiry index (`date_ttl`) an earlier start made, with a log line, so records are no longer deleted by age. |
| `LOG_DISK_LIMIT` | The disk limit of every store that keeps records (`requests`, `errors`, `sessions`, `feedback`, `flag_reports`, `signals`, `consents`, `signin_attempts`), each by itself: a share of the disk the database runs on (`5%`, the default) or a size (`5GB`, `500MB`). Records have no expiry; when a store reaches its limit the oldest are deleted first (by `date`, in batches) and the newest stay, so a new record is always stored and a write never waits for the cap. Measured as MongoDB's data size (`collStats.size`). Zero, negative or junk stops the start. `LOG_PRUNE_INTERVAL_SECONDS` (default 30) is how often a store is checked after writes. `/api/health` lists every store's size, limit and share used. The same name is used by the NLP API. |
| `UPSTREAM_TIMEOUT_MS` / `TAG_SEARCH_TIMEOUT_MS` | A call to the NLP, chat or query API ends after `50000` ms (a 504 `timeout`), a tag search lookup after `10000` ms (a 503 `tagSearchUnavailable`); both inside one 55 s budget the chat route shares between the chat call and its tag lookups (a lookup gets at most what is left of it), before the routes' 60 s limit. `MONGODB_SERVER_SELECTION_TIMEOUT_MS` (default 5000) is how long a request looks for the database before its call fails (the driver's own 30 s held every request of a down database). |
| `MAPTILER_KEY` | MapTiler key used by the `/api/geocode` route. |

### Authentication

| Variable | Description |
|----------|-------------|
| `NEXTAUTH_SECRET` | NextAuth signing secret. |
| `NEXTAUTH_URL` | Canonical URL of the deployment (NextAuth). |
| `CREDENTIALS` | Shared accounts, `"user1:secret1;user2:secret2"`. A secret is the password or, better, its hash from `node scripts/hash-password.mjs` (`scrypt:<salt>:<hex>`); compared in constant time. |
| `MAIL_ACCOUNT` | From address of sign-in code mails (e.g. `no-reply@findthatspot.io`). |
| `MAIL_IMAP`, `MAIL_PORT` | Mail server host and SMTP port (465 = implicit TLS) used to send sign-in codes. |
| `EMAIL_ALLOWED_DOMAINS` | Comma-separated email domains allowed to sign in by code (e.g. `dw.com,dot.studio`). Unset or `*` = all addresses. |
| `MAIL_USERNAME`, `MAIL_PASSWORD` | Login of the mailbox that sends them. |
| `APP_SALT` | Salt used to pseudonymise usernames before they reach the backends. |
| `TEST_ACCOUNTS` | Comma-separated user names or emails of shared test accounts; they keep their name as user id in the logs. |
| `HTTP_BASIC_AUTH` | Optional `"user:pass"` basic-auth gate for the whole site (see `src/proxy.ts`). |
| `SPOT_TEST_SIGN_IN` | `1` adds a sign-in without password (`test-sign-in`, user `e2e-test`) for the browser smoke test against a local stack. Ignored when `NODE_ENV` is `production` (every `next build`). |

### Client (`NEXT_PUBLIC_*`, inlined at build time)

| Variable | Description |
|----------|-------------|
| `NEXT_PUBLIC_API_BASE_URL` | Base URL the browser calls back into (defaults to `http://localhost:3000`). |
| `NEXT_PUBLIC_SITE_URL` | Public site URL, used in share links and metadata. |
| `NEXT_PUBLIC_ENVIRONMENT` | Environment shown in the UI; gates production-only menu items. |
| `NEXT_PUBLIC_VERSION` | Version string displayed in the header. |
| `NEXT_PUBLIC_MAINTENANCE` | Set to show the maintenance dialog instead of the app. |
| `NEXT_PUBLIC_PMTILES_URL` | URL of the Protomaps `.pmtiles` basemap archive (requires CORS + range requests). |
| `NEXT_PUBLIC_PROTOMAPS_FLAVOR` | Basemap flavor: `light`, `dark`, `white`, `grayscale`, `black`. |
| `NEXT_PUBLIC_PROTOMAPS_LANG` | Basemap label language (e.g. `en`, `de`). |
| `NEXT_PUBLIC_TOMTOM_KEY` | TomTom key for the satellite tile layer. |
| `NEXT_PUBLIC_GOOGLE_MAPS_API_KEY` | Google Maps key for the Street View pane. |
| `NEXT_PUBLIC_NOMINATIM_API` | Nominatim endpoint for address search. |
| `NEXT_PUBLIC_TAG_INFO_API` | taginfo endpoint used for OSM tag autocomplete. |
| `NEXT_PUBLIC_MATOMO_URL`, `NEXT_PUBLIC_MATOMO_SITE_ID` | Matomo analytics. |

---

## 🔑 Features

- Leaflet-based map viewer with OSM, satellite, and vector tile layers
- Natural language query input
- Session saving & restoring (via MongoDB)
- Integrations with:
  - Google Maps & Street View
  - OpenStreetMap
  - Export to GeoJSON / KML

---

## 🧩 Part of the SPOT System

The frontend communicates with:
- [`central-nlp-api`](https://github.com/dw-innovation/kid2-spot-central-nlp-api) — to convert NL to structured query
- [`osm-query-api`](https://github.com/dw-innovation/kid2-spot-osm-query-api) — to visualize results on the map

This is the main user-facing module.

---

## 🔗 Related Docs

- [Main SPOT Repo](https://github.com/dw-innovation/kid2-spot)
- [Central NLP API](https://github.com/dw-innovation/kid2-spot-central-nlp-api)
- [OSM Query API](https://github.com/dw-innovation/kid2-spot-osm-query-api)

---

## 🙌 Contributing

We welcome contributions of all kinds — from developers, journalists, mappers, and more!  
See [CONTRIBUTING.md](https://github.com/dw-innovation/kid2-spot/blob/main/CONTRIBUTING.md) for how to get started.
Also see our [Code of Conduct](https://github.com/dw-innovation/kid2-spot/blob/main/CODE_OF_CONDUCT.md).

---

## 📜 License

Licensed under [AGPLv3](../LICENSE).
