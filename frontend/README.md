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

### Unit tests

`pnpm test` runs the unit tests under `tests/unit/` with [vitest](https://vitest.dev) in Node
(no browser): the query editor's edits, the reading of distances, the mapping of API errors to
messages and the like. `@/` resolves to `src/` as in the app (`vitest.config.mts`). Logic that
lives in a component is moved into `src/lib/` first, so it can be tested without rendering.

### The IMR schema

The query API owns the schema of the queries the frontend sends it
(`kid2-spot-osm-query-api/app/schemas/imr.v2.json`); [schemas/imr.v2.json](schemas/imr.v2.json)
is a byte-identical copy. `pnpm check:imr-schema` fails when the copy differs from a query API
checkout next to this one (or the file `IMR_SCHEMA_SOURCE` names; without either it skips that
part, `--strict` makes that a failure), or when the operators and the node, edge and area types
in `src/types/spotQuery.ts` differ from the schema's.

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
| `SPOT_API_URL` | Base URL of the one SPOT API (`api/`), **read when the site is built** (`next build`, and when `next dev` starts): every `/api/*` path except next-auth's `/api/auth/*` that the website has no route for goes there (a fallback rewrite in `next.config.js`). The consent, saved sessions, feedback, signals, flag reports and error records are answered by the API now (it reads the same session cookie, so it needs this site's `NEXTAUTH_SECRET`, `NEXTAUTH_URL`, `APP_SALT` and `MONGODB_*`). Default `http://127.0.0.1:8080`. |
| `SPOT_CHAT_API` | Optional base URL of the [SPOT Chat API](https://github.com/dw-innovation/kid2-spot-chat). When set, it replaces `NLP_API` for sentence → query. |
| `SERVICE_TOKEN_SECRET` | **Secret**, 16 characters or more, the same as the NLP, chat, tag search and query APIs have. Every call from this app's server to them carries a short-lived token signed with it (`src/lib/serviceToken.server.ts`); the user's session token is no longer forwarded. |
| `SERVICE_AUTH` | `on` (default) or `off`: send no token (local development against services that run with `SERVICE_AUTH=off`). |
| `SPOT_CHAT_API_KEY` | The older `X-API-Key` for the SPOT Chat API; sent next to the token when set, no longer needed. |
| `SPOT_TAG_SEARCH_URL` | Tag search used to turn the chat API's entity names into OSM filters (default `https://tags.findthatspot.io/api/search`). |
| `OSM_API` | Base URL of the [OSM Query API](https://github.com/dw-innovation/kid2-spot-osm-query-api) (run/validate a Spot query). |
| `ENVIRONMENT` | Runtime environment forwarded to the NLP API (`development`, `production`). |
| `MONGODB_URI` | MongoDB connection string for saved sessions and error reports (the API writes those now; the website still uses it for sign-in, the request records and the error records of its own routes). |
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
| `EMAIL_ALLOWED_DOMAINS` | Comma-separated email domains allowed to sign in by code (e.g. `dw.com,dot.studio`). Unset or `*` = all addresses (who may sign in is a decision for the team). |
| `SIGN_IN_LIMIT` | Sign-in attempts (passwords and code requests) per account in 15 minutes, counted in `signin_attempts` by a hash of the account: 10 by default, `off` switches it off. |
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
| `NEXT_PUBLIC_REPORT_URL` | Optional: a link "Report a problem" in the feedback panel (the team's report form); no link when unset. |
| `NEXT_OUTPUT` | Build-time setting, not `NEXT_PUBLIC`: `standalone` makes `next build` produce a self-contained server (`.next/standalone`) for a container image; unset builds as before. |
| `NEXT_PUBLIC_PMTILES_URL` | URL of the Protomaps `.pmtiles` basemap archive (requires CORS + range requests). |
| `NEXT_PUBLIC_PROTOMAPS_FLAVOR` | Basemap flavor: `light`, `dark`, `white`, `grayscale`, `black`. |
| `NEXT_PUBLIC_PROTOMAPS_LANG` | Basemap label language (e.g. `en`, `de`). |
| `NEXT_PUBLIC_TOMTOM_KEY` | TomTom key for the satellite tile layer. |
| `NEXT_PUBLIC_GOOGLE_MAPS_API_KEY` | Google Maps key for the Street View pane. |
| `NOMINATIM_API` | Nominatim endpoint for the area lookups, called by the app's server (`/api/areas`; signed-in users only, cached for an hour, at most one call per second per instance, a User-Agent); falls back to `NEXT_PUBLIC_NOMINATIM_API`. |
| `GEOCODER` | `maptiler` (default, needs `MAPTILER_KEY`) or `nominatim`: `/api/geocode` (the address box and "show me X" in the chat) then asks Nominatim (`NOMINATIM_API`) through the app's server, cached and paced to one call a second, and answers in the same shape. For a deployment without a MapTiler key. |
| `NEXT_PUBLIC_NOMINATIM_API` | The older name of `NOMINATIM_API` (the browser no longer calls Nominatim). |
| `NEXT_PUBLIC_TAG_INFO_API` | taginfo endpoint used for OSM tag autocomplete. |
| `NEXT_PUBLIC_MATOMO_URL`, `NEXT_PUBLIC_MATOMO_SITE_ID` | Matomo analytics: off for every user until they switch it on in the privacy text (an older stored "on" is reset once); events carry fixed names only, never what the user typed, session, area or place names. |

---

## 🔑 Features

- Leaflet-based map viewer with OSM, satellite, and vector tile layers
- Natural language query input
- Session saving & restoring (via MongoDB)
- Integrations with:
  - Google Maps & Street View
  - OpenStreetMap
  - Export to GeoJSON / KML

### Safeguards and privacy

- **The user's agreement to store what they type.** Before the first message the app shows the AI notice and
  asks whether what the user types may be stored (two equal buttons; no message is sent before an answer). The
  answer is kept per user in `consents` (pseudonymous user id, the answer, the time, the wording's version and the
  last 50 answers) through `/api/consent` (GET, POST `{agreed}`), and can be withdrawn or given again from the
  Actions menu (Privacy). Every request to the NLP and the chat API carries `X-Spot-Log-Consent: yes|no`; without
  the agreement no record holds text (`REQUEST_LOG`), and the platform log gets the prompt only with it. The
  wording (`src/lib/consent.ts`, `CONSENT_VERSION`) is a draft for legal review. Only an agreement to the current
  `CONSENT_VERSION` counts: after a change of the wording the user is asked again (a refusal holds). The page sends
  `X-Spot-Log-Consent: no` to the app's routes while its answer is not an agreement, so a message sent while a
  withdrawal is being saved keeps no text; a withdrawal that cannot be saved is shown. The feedback thumbs without
  the agreement are kept alone (no share link with the sentence and the search, no comment; the record says
  `consent`).
- **Declined messages** (the chat API's `refusal`): never searched; a self-harm reply gets a help card with the
  helpline directory link and tap-to-call numbers (the country from the browser's language goes to the chat API
  for it, not logged); a harmful purpose closes the chat with a "Start a new chat" button. The text of a
  self-harm message is never stored, with or without the agreement (decided 29 Nov 2026): the request record
  holds `selfHarmRecord` instead (the rule that flagged it, its language, its length, and the trigger words only
  with the agreement). The help card's "Flagged by mistake?" button (two clicks) sends that one message to
  `/api/reportFlag`, which stores it in `flag_reports` (a store with the disk limit).
- **The rest of the interface.** "Show my position" (a button under the zoom buttons: the browser asks for
  the position only after the click, the map moves to about 1 km around it, nothing is sent; "near me" in a search still
  means the visible map). "Show me Paris" (the chat's `focus`) only moves the map to the place, with the address box's
  geocoder. The download dialog has a third file, "GeoJSON with raw OSM tags" (`@id`, `@set` and every tag as a property
  of its own, for GIS tools). The legend has "Density of results" (off by default: a soft disc for each result). When the
  chat's tag candidates are close it shows them as buttons under its reply (a click sends "By X I mean Y"). The start
  panel says in one line what SPOT cannot do. After a thumbs-down the feedback panel offers reasons from a fixed list
  (place, objects, distance, other; kept with or without the agreement, never text). The chat panel's "Undo" puts the
  last change of the chat back; an undo and a hand edit of the search (the entity editor, the relation values, the JSON
  editor) are counted as signals: `/api/signal` stores only the name and the time in `signals` (a store with the disk
  limit), at most one per name every 5 seconds. The map draws the part of an area that was searched ("the north of
  Hamburg"), cut like the query API cuts it. `/api/chatModel` gives the model's name (read from the chat API's `/health`)
  so the note names it before the first answer.
- **The AI note** (`components/AiNote`): one short, permanent line in the interface, on every screen and before
  sign-in, with the links "How it works", "Usage rules" and "Privacy" (draft pages of the info dialog: `howitworks`,
  `usage`, `legal` in `lib/const/strings/info.ts`) and the model's name once the chat has answered (the chat API's
  `model`). All the texts are drafts for the team's and the DPO's review; square brackets are for the DPO. The
  `CONSENT_VERSION` changed with the agreement's purpose wording, so users are asked again.
- **Replies are plain text** (no Markdown, links or images), in a polite live region a screen reader reads out.
- Map attribution on every base map; Google Street View loads only when it is opened; a sentence is at most 2,000
  characters.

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
