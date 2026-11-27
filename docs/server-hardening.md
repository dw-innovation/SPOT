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

## Not covered here

- The tag bundle editor (`SPOT-osm-editor`, INF27: it needs a login). It is not in the Lodestar worktrees until
  session 23a; the same rule applies once it is: no public route without a login, `HTTP_BASIC_AUTH` or the
  proxy's own basic auth in the meantime.
- TLS between containers on one host (plain HTTP on the private Docker network is accepted).
- The live PostgreSQL and MongoDB (their own access lists).
