# The SPOT demo: build, test locally, deploy

The demo is the whole SPOT pipeline (PostGIS with the small extracts, Elasticsearch, MongoDB, the one API
(the tag search, the query, the NLP, the chat and the website's `/api` routes as modules of one process), the frontend), the analytics app with clearly labelled demo data, and a monitor with a
status page, as separate Compose projects on a small server next to other sites behind a shared Caddy (the "front door"). It is production code with settings only:
nothing here changes a pushed branch. Nothing in this folder names a server, a domain or a secret: those are settings in
git-ignored files (`.env`, `monitor.env`, `spot.caddy`). A server's own layout and notes go in a git-ignored
`deploy/SERVER.local.md` (`deploy/*.local.md` is ignored).

```
deploy/
  build.sh                 builds every image from this repository's folders, tags spot-demo/<service>:<sha>, writes images.env
  save-images.sh           writes the images as .tar.gz files, with SHA256SUMS, for `docker load` on the server
  demo/                    Compose project spot-demo: compose.yaml, .env.example, data scripts, the two Dockerfiles
  monitor/                 Compose project spot-monitor: compose.yaml, monitor.env.example, the monitor's Dockerfile
  caddy/                   the two site blocks (spot.caddy.example) and the script that sets the passwords and writes them
  gate/                    Compose project spot-gate: the password page in front of both sites (gate.py, stdlib only)
```

## What runs where

| Name | What | Memory limit | Network |
|---|---|---|---|
| `db` | PostGIS 16, `osm_full` (all tags, speed, name and opening-hours objects), `shared_buffers` 256 MB | 1.0 GB | demo |
| `es` | Elasticsearch 8.6.2, heap 512m, security on | 1.1 GB | demo |
| `mongo` | MongoDB 7, WiredTiger cache 0.25 GB | 0.4 GB | demo |
| `api` | the one API: tag search (sentence model, CPU), query, NLP, chat, the website's `/api` routes; one process | 1,300 MiB (the highest measured peak, 1,019 MB, plus 25 %; the four services it replaces had 1,024 + 560 + 307 + 307 = 2,198 MiB) | demo |
| `spot-frontend` | the frontend, `next build` standalone | 0.5 GB | demo and front |
| `spot-analytics` | the analytics app under `/analytics` | 0.25 GB | demo and front |
| `spot-tiles` | the basemap (a PMTiles file), a static Caddy | 0.1 GB | demo and front |
| `spot-status` | the monitor and the status page (project spot-monitor) | 0.3 GB | demo and front |
| `spot-gate` | the password page of both sites (project spot-gate) | 64 MB | front |

"front" is the network of the shared front door's Caddy (`FRONT_NETWORK`). Only the four `spot-*` services of the demo and the monitor join
it (and `spot-gate`, which joins only that network), under names no other project on the server uses (check `docker ps` first; the other sites' containers are not touched). No
port is published by any of them.

**Passwords.** Each site asks for one password on its own page (one field, "Open the demo", a signed cookie for 30 days,
8 attempts per 10 minutes per address), not the browser's password box: `spot.<domain>` (the demo) and `status.<domain>` (status and analytics). The
demo's apps have no such page and stay unchanged, so a small gate in front serves it (`gate/`, project `spot-gate`): Caddy
asks it about every request (`forward_auth`); without its cookie a page view gets the page (401, at the address asked for, so
the reload after the right password shows that page) and anything else a bare 401. The passwords are bcrypt hashes in the
gate's secrets file (Caddy's `hash-password`), nothing else. Behind it the demo behaves like production, including the
email login code. The monitor's page and the analytics app refuse to serve without a password of their own; Caddy passes an
internal login on to them after the gate let the visitor in (`header_up Authorization`).

**One address for status and analytics** (decision O). The analytics app can run under a base path through a setting
(`ANALYTICS_BASE_PATH=/analytics`, a build-time setting of the app, unset = the root as before), so `status.<domain>` serves the
status page at `/` and the analytics app at `/analytics`, two tabs linking to each other, with one password. The second name
(`analytics.<domain>`) is not needed. Two separate processes: the monitor survives a crash of the demo, and the analytics app
(personal data) has its own database, `SPOTDemoAnalytics`, apart from the frontend's real records.

## On this machine (before the server)

```bash
cd deploy
./build.sh                                   # images; tags in images.env (the folders must be committed)
demo/tiles.sh 20261128 data/                 # once: the basemap of the demo region (Protomaps' daily build, ~270 MB)
demo/prepare-data.sh                         # once: the PostGIS and Elasticsearch data directories (needs ./bench stack up)
./save-images.sh                             # the images as files
```

The data is made here, never on the server: `prepare-data.sh` restores `osm_full` of the Lodestar stack into a PostGIS of the
demo's settings, indexes the tag search into an Elasticsearch of the demo's settings (the committed index file, both the bundle
and the colour index), and packs the two data directories (`pgdata.tar.gz`, `esdata.tar.gz`), the sentence model
(`hfmodel.tar.gz`) and a `SHA256SUMS`. The server unpacks them (`load-data.sh`) and sets its own passwords
(`set-passwords.sh`): the prepared PostGIS data carries a throw-away password.

The local test is `demo/make-local-env.sh` (random secrets, the hub settings read from the chat's `.env`), the data loaded with
`demo/load-data.sh`, `docker compose` of the demo with `compose.local.yaml` as a second file (it pins every container to four
cores), the monitor, and a stand-in for the front door (`caddy/compose.local-test.yaml`, plain HTTP).

## On the server (what to do, in order)

Everything here is done over `ssh`. `<deploy-root>` is the folder for the demo's projects on the server (for example
`/srv`), `<front-door-caddy-dir>` the folder of the front door's Caddyfile, `<front-door-container>` its Caddy container;
nothing is cloned there. On the server they hold:

```
<deploy-root>/spot-demo/     compose.yaml .env images.env tiles.Caddyfile load-data.sh set-passwords.sh mint-monitor-token.sh
                    caddy/ (spot.caddy.example, set-spot-password.sh)   data/ (the four data files and SHA256SUMS)
<deploy-root>/spot-monitor/  compose.yaml monitor.env images.env .env (only FRONT_NETWORK)
<deploy-root>/spot-gate/     compose.yaml images.env .env (only FRONT_NETWORK) secrets/gate.secrets (700/600, owner 10001)
```

The scripts find `images.env` beside them (the server) or one folder up (`deploy/` here).

1. **Record before.** The HTTP status of the server's other sites (`curl -sS -o /dev/null -w '%{http_code}'`), `docker ps`,
   `free -h`, `df -h`; back up the front door's Caddyfile (`cp -p Caddyfile Caddyfile.before-spot`).
2. **Swap.** `fallocate -l 4G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile`, and one line in
   `/etc/fstab` (`/swapfile none swap sw 0 0`). `vm.max_map_count` is already enough for Elasticsearch.
3. **Names.** `spot.<domain>` and `status.<domain>` resolve through the server's wildcard record; for any other name an A
   record is added first and `dig +short` must show the server before step 9 (the certificate authority limits failed
   attempts).
4. **Copy.** `rsync` the folders `demo/` and `monitor/` (the two `compose.yaml` files, `.env.example`, `monitor.env.example`,
   `tiles.Caddyfile`, the scripts) and the images' `images.env`; `scp` the tarballs; `docker save | gzip | ssh <server>
   'gunzip | docker load'` for each image of `save-images.sh` (the front door's Caddy image is already there); or copy the
   tarballs and check `SHA256SUMS` on arrival, then `gunzip -c <file> | docker load`. The pinned PostGIS, Elasticsearch and
   MongoDB images are named by digest in `compose.yaml`, and a tarball saved from this machine's image store loads without
   that digest (untagged): on the server pull those three by their digest instead (`docker pull <image>@sha256:...`, the exact
   bytes the digest pins; no build). Check `SHA256SUMS` of the data too. Delete the image tarballs after loading.
5. **Secrets, names only.** Generated on the server straight into the files, never printed: in `<deploy-root>/spot-demo/.env` `PG_PASSWORD`,
   `ES_PASSWORD`, `SERVICE_TOKEN_SECRET`, `NEXTAUTH_SECRET`, `APP_SALT`, `HEALTH_TOKEN`, `ANALYTICS_INTERNAL_AUTH`
   (`analytics:<random>`), in `<deploy-root>/spot-monitor/monitor.env` `MONITOR_DASHBOARD_PASSWORD`; `openssl rand -hex 32`. Given by the
   user: `LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL` (the run's own hub key), the mail settings `MAIL_ACCOUNT`, `MAIL_IMAP`,
   `MAIL_PORT`, `MAIL_USERNAME`, `MAIL_PASSWORD` (the sender account's SMTP settings, never printed; port 587 means STARTTLS), and the two visitors' passwords (step 9). `chmod 600` both files. There is no MapTiler key and no other outside key: the places come from the
   public Nominatim (paced to one call a second by the app), the basemap is the demo's own file.
6. **Data.** `demo/load-data.sh <folder with the tarballs>` unpacks the PostGIS and Elasticsearch data, the model and the
   basemap into the named volumes (`spot-demo-pgdata`, `-esdata`, `-hfmodel`, `-tiles`; MongoDB's volume is created empty). Then `demo/set-passwords.sh`.
7. **Start the demo.** `cd <deploy-root>/spot-demo && docker compose --env-file .env --env-file images.env up -d`; wait for all healthy.
   Check from inside the front door before any site block: `docker exec <front-door-container> wget -qO- http://spot-frontend:3000/api/health`.
8. **Start the monitor.** `<deploy-root>/spot-demo/mint-monitor-token.sh --write <deploy-root>/spot-monitor/monitor.env` (90 days), then in
   `<deploy-root>/spot-monitor` `docker compose --env-file images.env --env-file .env up -d` (`.env` names `FRONT_NETWORK`). It runs one
   canary at start. `MONITOR_NIGHTLY_OFFLINE=off` (the image holds no repositories).
9. **The front door.** Start the gate: copy `gate/compose.yaml` to `<deploy-root>/spot-gate`, with `images.env` (`TAG_GATE`) and a
   `.env` naming `FRONT_NETWORK`, then `caddy/set-spot-password.sh --caddy-dir <front-door-caddy-dir> --container
   <front-door-container> --gate-dir <deploy-root>/spot-gate --monitor-env <deploy-root>/spot-monitor/monitor.env --demo-env <deploy-root>/spot-demo/.env`;
   it asks for the two passwords twice and writes their hashes and a cookie key into the gate's secrets file, then the
   site blocks into the untracked `spot.caddy` (to set random passwords without prompts, put them in `SPOT_PASSWORD` and
   `STATUS_PASSWORD` of the environment and hand them to the user in the report only). Then `docker compose --env-file
   images.env --env-file .env up -d` in `<deploy-root>/spot-gate` (the secrets file must exist first). The script validates and
   reloads Caddy (a reload, never a restart) and restores the old files if they do not validate. Only then add one line
   `import spot.caddy` at the end of the front door's Caddyfile (an import of a file that does not exist yet would not validate),
   `docker exec <front-door-container> caddy validate --config /etc/caddy/Caddyfile`, then `caddy reload` the same way; on a
   failed validation put the backup back. Where the front door's Caddyfile is tracked in a repository, commit the `import` line there and
   put `spot.caddy` in its `.gitignore` (it holds the internal logins).
10. **Demo data for the analytics tab.** `docker exec spot-demo-spot-analytics-1 node demo/demoData.mjs generate`.
11. **Start page.** Where the front door has a start page that lists the sites, back it up and add a card for each new site
   in the style of the others (the app's mark as an SVG beside it, the app's colours).
12. **Check again** the first step's list; the other sites must answer as before.

**The query editor.** The frontend hides the header's "Query" button (the editor of the search as JSON) when
`NEXT_PUBLIC_ENVIRONMENT` is `production`, and that value does nothing else; production has never shown it. The demo's
image is built with `demo` (`demo/frontend.Dockerfile`), so the demo shows the editor; `--build-arg
NEXT_PUBLIC_ENVIRONMENT=production` hides it again.

**Update.** Build here, copy the new image, set its tag in `images.env`, `docker compose up -d` (only changed services restart).
When `sql/speed.sql` changed since the data was prepared (the road and line numbers added `spot_ref_tokens`, the road and line numbers),
run it once on the demo's database as well, before or after the query API's new image: copy the file
(`scp SPOT-osm2pgsql-docker/sql/speed.sql <server>:<deploy-root>/spot-demo/`), then `docker exec -i spot-demo-db-1 psql
-U postgres -d osm_full -v ON_ERROR_STOP=1 < <deploy-root>/spot-demo/speed.sql`. It is idempotent: on the demo's data of
29 Nov it only builds `planet_ref_tokens_gin` (about 80 s and 7 MB on this machine for the 5 M rows, with the demo's
`maintenance_work_mem`; reads go on meanwhile) and runs `ANALYZE`. Check: `docker exec spot-demo-db-1 psql -U postgres -d
osm_full -Atc "SELECT obj_description('planet_ref_tokens_gin'::regclass, 'pg_class')"` prints `spot_ref_tokens <md5>`.
The query API (`NAME_MATCH=auto`, the demo's default) reads the index once it is there (within `SPEED_CHECK_SECONDS`,
30 s) and reads no `ref` without it, so either order is safe; never set `NAME_MATCH=wide` before it ran (every name test
with a digit would fail). Roll back: `DROP INDEX planet_ref_tokens_gin` (the old API never reads it).
**Roll back.** Put the previous tag back and `up -d`; for the front door remove the `import spot.caddy` line and reload Caddy.
The gate in particular: put back the `spot.caddy` saved before it (`basic_auth`, the browser's box) and reload Caddy; the
gate's project can then stop (`docker compose down` in `<deploy-root>/spot-gate`, no `-v`).
**Clear the demo data.** `docker exec spot-demo-spot-analytics-1 node demo/demoData.mjs remove`: deletes exactly the records marked
`demo: true`, nothing else (`status` counts both). **Change a password.** Run `caddy/set-spot-password.sh` again (no restart: the gate reads its secrets file again when it
changes; a new password ends that site's cookies). `--hashes-from <file>` keeps the passwords and only writes the files
again, taking the hashes from the gate's secrets file or from an old `spot.caddy` with `basic_auth` (to move from Caddy's `basic_auth` to the gate).

**Rolling back to the four services** (the one API replaced them in December 2026). The API's image is `spot-demo/api` (tag `TAG_API` in
`images.env`); the old images were `spot-demo/tagsearch`, `osmquery`, `nlp` and `chat` (`TAG_TAGSEARCH`, `TAG_OSMQUERY`, `TAG_NLP`, `TAG_CHAT`).
To go back, check out the commit before the API replaced them (its `benchmark/deploy/demo/compose.yaml` has the four services and `build.sh`
builds them), load the old images (they stay on the server until the API has run for a while: do not prune them), put their tags in
`images.env`, build the frontend with the old settings (no `SPOT_API_URL`: its routes were in the website then) and `up -d`; the data
volumes are the same. The monitor's four addresses (`MONITOR_NLP_URL`, `_CHAT_URL`, `_TAGSEARCH_URL`, `_QUERY_URL`) are all
`http://api:8080` now; the old ones were `http://nlp:8080`, `http://chat:8000`, `http://tagsearch:8080`, `http://osmquery:5000`.

**Never on the shared server:** `docker system|image|builder|volume prune`, `down -v` of another project, a Caddy restart
instead of a reload, publishing a port.

## The monitor

`deploy/monitor/` is session 23b's monitor pointed at the demo: availability every 5 minutes, the canary hourly (six cases on
both paths; the sixth, a Cyrillic one, is "known weak" and not counted), alerts off, `./bench quick` off, the nightly offline run
off. The hub cost of the canary as configured: about USD 0.025 a run, 0.6 a day, 17.7 a month at list prices; every second hour
halves it (`MONITOR_CANARY_INTERVAL=7200`). The status page also shows the weekly counts of refused messages per category and of
self-harm flags per rule (counts only; a spike means over-flagging), read from the frontend's request records.
