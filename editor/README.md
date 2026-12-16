# SPOT OSM tag editor

A small SvelteKit app to search the tag bundles SPOT knows, browse all of them, and suggest a
change or a new bundle. A suggestion becomes a pull request against **the one tag list of SPOT**,
the tag search repository's `datasets/SPOT_OSM-tag-bundles.csv` (`kid2-spot-osm-tag-search-api`;
its README says how the list is edited and checked).

## What it reads and writes

- **Search** (`/`): the tag search's `GET /search_osm_tag_v2` (`TAG_API`), asked by this app's
  server with the SPOT service token.
- **All bundles** (`/bundles`): the tag search's `GET /bundles` (`BUNDLE_LIST_URL`, default
  `/bundles` next to `TAG_API`), the whole list with its version, through this app's
  `/api/bundles`. The editor keeps no copy of the list of its own.
- **Suggestions** (`/api/create-pr`, `/api/create-bundle`): a branch, one commit and a pull request
  in `BUNDLE_REPO` (default `dw-innovation/kid2-spot-osm-tag-search-api`) on `BUNDLE_FILE`
  (default `datasets/SPOT_OSM-tag-bundles.csv`), with the server's `GITHUB_TOKEN`. Only the row
  that changes is rewritten (in the list's standard form), so the diff shows that row only; a new
  bundle gets a new UUID and empty `area/point` and `core/prop` for the reviewer. The pull request
  says what the reviewer still has to do: run `python -m app.search_engine.bundle_sheet` on the
  branch (the list's checks, and the index file the search is filled from).

## Settings

| Variable                          | Default                                      | What                                                                                                      |
| --------------------------------- | -------------------------------------------- | --------------------------------------------------------------------------------------------------------- |
| `TAG_API`                         | none                                         | The tag search's search route, e.g. `https://tags.example/search_osm_tag_v2`.                             |
| `BUNDLE_LIST_URL`                 | `/bundles` next to `TAG_API`                 | The tag search's bundle list.                                                                             |
| `SERVICE_TOKEN_SECRET`            | none                                         | The secret the SPOT services share (16 characters or more); the tag search refuses calls without a token. |
| `SERVICE_AUTH`                    | on                                           | `off` sends no token (local development only).                                                            |
| `BUNDLE_REPO`                     | `dw-innovation/kid2-spot-osm-tag-search-api` | Where suggestions go (`owner/repository`).                                                                |
| `BUNDLE_FILE`                     | `datasets/SPOT_OSM-tag-bundles.csv`          | The tag list in that repository.                                                                          |
| `GITHUB_TOKEN`                    | none                                         | Token that may open branches and pull requests there.                                                     |
| `GITHUB_ASSIGNEE`                 | none                                         | Who gets the pull requests assigned.                                                                      |
| `EDITOR_PASSWORD` / `EDITOR_USER` | none / `spot`                                | A password in front of every page and route (Basic Auth); unset, the editor is open.                      |

All are read at run time (`.env.example` has them).

## Developing

```sh
pnpm install
pnpm dev          # http://localhost:5173
pnpm test         # vitest: the CSV rows, the token, the settings, the bundle list, the pull request
pnpm check        # svelte-check
pnpm build
```
