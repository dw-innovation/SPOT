# Server hardening: service token, closed ports, Elasticsearch login (runbook)

For the team's server, once the `lodestar` branches are merged. Everything here was tried on the local stack
only (`kid2-spot-benchmark`, `./bench offline --stack`); nothing on a server has been changed. Do it in a
maintenance window: the services restart, and the frontend and the services must change together.

## What changes

- Every service but its `/health` needs a **service token**: a short-lived signed token (HS256) made from one shared
  secret, `SERVICE_TOKEN_SECRET`. The frontend makes its own for each call; the NLP and the chat make one for the
  tag search. The user's session token is no longer forwarded (FE1, QA5, NLP6, TS10).
- Every port is bound to `127.0.0.1` in the compose file (QA5, INF9); a reverse proxy with TLS is the only thing that
  faces the network.
- Elasticsearch runs with security on and the tag search signs in (INF8).
- Each container reads only its own secrets, `env/<service>.env` (INF22).

## Steps

1. **Make the secrets** (on the server, once; keep them out of git):
   ```
   openssl rand -hex 32     # SERVICE_TOKEN_SECRET (the same in every service and the frontend)
   openssl rand -hex 24     # ELASTIC_PASSWORD
   ```
2. **Files.** In the umbrella checkout: copy `env/*.env.example` to `env/<service>.env` and fill them (database
   password only in `osmquery.env`, the LLM hub key only in `central_nlp.env` and `chat_api.env`,
   `SERVICE_TOKEN_SECRET` in all four). Put `ELASTIC_PASSWORD=...` in the root `.env` and the same value as
   `SEARCH_ENGINE_PASSWORD` in `env/osmtagsearch.env`. The old shared `.env` is no longer read by the containers.
   Do not carry over `AUTH_ENABLED=false` or `SERVICE_AUTH=off` from an older env file: either switches the token
   check off (the query API's old sample had `AUTH_ENABLED=false`); `grep -E 'AUTH_ENABLED|SERVICE_AUTH' env/*.env`
   must print nothing or only `true`/`on`.
3. **Frontend.** Set `SERVICE_TOKEN_SECRET` (the same value) in its hosting settings. The
   NLP, query, chat and tag search URLs stay as they are. The frontend deployment and the services must go live
   together: a frontend without the secret is refused (401) by every service, and services without it do not start.
4. **Elasticsearch.** An existing data folder, created with security off, takes the password at the next start
   (`ELASTIC_PASSWORD`); check with `curl -u elastic:... http://127.0.0.1:9200/_cluster/health`. Without the
   password the same call must answer 401.
5. **Start:** `docker compose pull && docker compose up -d`. Each service refuses to start without a secret of 16
   characters or more; `docker compose logs <service>` says so.
6. **Reverse proxy and TLS.** The ports are now on loopback. Terminate TLS in front (the host's Caddy or nginx), for
   example one site per public service: the query API and the NLP are called by the frontend's server only; they
   need no public name at all if the frontend runs on the same host or a private network. Do not publish the tag
   search, Elasticsearch, MongoDB or PostgreSQL. A host firewall (`ufw default deny incoming`, allow 22, 80, 443)
   is the second line.
7. **Check from outside:** `nmap -p 3000,4000,5000,8000,9200 <host>` shows them closed or filtered; from the host,
   `curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:3000/run-spot-query` is 401, and the same with a
   token is not (`python3 app/service_auth.py mint --sub check --scope monitor --days 1` in any service checkout,
   with `SERVICE_TOKEN_SECRET` set).

## A read-only monitor token

The monitor (session 23b) uses its own long-lived token with the scope `monitor` and the name `monitor`, so the
logs and the analytics can leave its traffic out:

```
SERVICE_TOKEN_SECRET=<the secret> python3 app/service_auth.py mint --sub monitor --scope monitor --days 90
```

It is accepted by every route that only reads (all of today's routes). A route that writes must ask for the scope
`service` (`authorize(headers, scopes=("service",))`), so the monitor's token cannot change anything. Mint a new
one before it expires; rotating the secret invalidates every token at once (restart all services and the frontend
with the new value).

## Rolling back

Put the old `.env` back and `SERVICE_AUTH=off` in each service's file (and the frontend), restart. That leaves the
services open again; do it only to get back up, and fix the cause the same day.

## Limits, logs, health checks and the images (session 20)

- **Images run as a fixed user (uid 10001), not root** (INF26). The tag search's model folder
  (`volumes/osmtagsearch/model`) must be readable by that user; if the folder is written to at run
  time (a first download), `chown -R 10001 volumes/osmtagsearch/model` once.
- **Health checks** (INF21) are in the images: `docker ps` shows `(healthy)`; the chat API, the NLP,
  the tag search and the query API answer `/health` without a token; Elasticsearch has its own in the compose.
- **Memory and process limits, log rotation** (INF23, INF28) are in `docker-compose.yml`: 1 GB per
  service, 3 GB for the tag search, 2 GB for Elasticsearch (`SPOT_NLP_MEM`, `SPOT_CHAT_MEM`,
  `SPOT_OSMQUERY_MEM`, `SPOT_TAGSEARCH_MEM`, `SPOT_ES_MEM` in `.env`); three log files of 10 MB per container
  (`SPOT_LOG_MAX_SIZE`, `SPOT_LOG_MAX_FILE`). Check `docker stats` after the first day and raise a limit that is
  close to its cap: a service killed for memory restarts (`restart: always`) and shows up as restarts in `docker ps`.
- **The chat API** (RM hand.13 to 16): it is in this compose; `env/chat_api.env` has `LLM_TURN_TIMEOUT=50`;
  `SPOT_CORS_ORIGINS` is empty by default (the frontend calls from its server; set an origin only for a browser that
  calls the API directly, never `*`); the built-in rate limit (`SPOT_RATE_LIMIT`, 30 a minute per user) counts per
  worker in memory, so add a global limit in the reverse proxy (for example 60 requests a minute per address on
  `/chat`) and TLS there.
- **Images in CI** (INF10): each repository's `Build image` workflow builds on every pull request and pushes tagged
  images (`sha-<commit>`, the branch) from `main` and `staging`; its `Tests` workflow runs the unit tests. Pin
  `*_TAG` in `.env` to a `sha-` tag for a release.

## Not covered here

- The tag bundle editor (`SPOT-osm-editor`, INF27: it needs a login). It is not in the Lodestar worktrees until
  session 23a; the same rule applies once it is: no public route without a login, `HTTP_BASIC_AUTH` or the
  proxy's own basic auth in the meantime.
- TLS between containers on one host (plain HTTP on the private Docker network is accepted).
- The live PostgreSQL and MongoDB (their own access lists).
