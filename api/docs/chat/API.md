# SPOT query builder API

Turns a chat message into a SPOT search query (area, entities, relations) and refines it over
several turns.

**The server keeps no state.** Every call sends the current query and the chat history, and gets
the updated ones back. Keep both in the frontend (component state, local storage, or your own
session store) and send them again with the next message. This means the server can restart or
run behind a load balancer without losing anything, and a user can edit the query by hand
between two messages.

## Running it

```bash
cp .env.example .env        # LLM_API_KEY and LLM_BASE_URL are required
docker compose up --build   # http://localhost:8000
```

Interactive docs are at `http://localhost:8000/docs` when `SPOT_DEBUG=1` is set.

| Variable | Meaning |
|---|---|
| `LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL` | the language model endpoint |
| `LLM_MODELS` | comma-separated models a request may choose with `model`; default: only `LLM_MODEL` |
| `SPOT_TAG_SEARCH_URL` | SPOT's tag search, default `https://tags.findthatspot.io/api/search` |
| `SPOT_TAG_CANDIDATES` | `on` (default) or `off`: the tag search's candidates for a name in the tools' notes and in `tag_candidates` (CAP-c1) |
| `SERVICE_TOKEN_SECRET`, `SERVICE_AUTH` | the service token (FE1): `/chat` and `/validate` need `Authorization: Bearer <token>` signed with this secret (16+ characters); `SERVICE_AUTH=off` is for local development only; the server does not start without a secret or `SPOT_API_KEY` |
| `SPOT_API_KEY` | the older way: a request may carry the header `X-API-Key: <value>` instead of the token |
| `SPOT_CORS_ORIGINS` | comma-separated origins for browser calls, default `*` |
| `SPOT_RATE_LIMIT` | `/chat` calls per minute, default `30`; `0` turns it off. Counted per user if the caller sends the key and an `X-Spot-User` header, otherwise per client address |
| `LLM_TURN_TIMEOUT` | seconds one `/chat` call may take before it ends with 504; default 45 (below the SPOT frontend's 50 s abort; `0` = off). While it is set, failed model calls are not retried automatically |
| `SPOT_DEBUG` | `1` enables `/docs`, fills `tool_calls` and makes `/health` detailed; off by default |

See "Going public" at the end for what to set on a public server, and "Inside the SPOT
frontend" for how this API fits into the existing SPOT system.

## POST /chat

One turn of the conversation.

```jsonc
{
  "message": "show me all bars next to rivers in cologne",  // required
  "query": null,        // the query from the previous response; null or omitted starts fresh
  "query_yaml": null,   // alternative to "query": the same thing as a YAML string
  "history": [],        // the "history" of the previous response, unchanged (see "Follow-up messages")
  "model": null,        // optional, one of the server's LLM_MODELS
  "country": null,      // optional, where the user is: a two-letter ISO code such as "DE"
  "search_result": null // optional, what the last search of "query" found (see "Results back to the chat")
}
```

**Results back to the chat.** The client runs the search, so it can tell the chat what came back:
`search_result` = `{status: found|empty|truncated|refused|error, total, sets: [{name, count, truncated}],
limit, areaKm2, counts: {node: n}, detail, examples: [{set, label}]}` (at most 10 sets, 5 examples of 160
characters, a detail of 400). The chat answers "how many?", "where is the first one?" and "why nothing?" from it
and does not invent results; a refused large area (`counts`, `detail`) gets a suggestion for a smaller area.
Send it only while the query is still the one that was searched. It is data for the model: never logged,
never stored, and without it a turn is exactly as before.

`country` is only used for the self-harm reply (see "Declined messages"): it picks the
helpline directory's page for that country and, where SPOT has checked them, local phone
numbers. Send it if the frontend knows it, e.g. from a site setting or the region part of the
browser's language (`navigator.language` "en-DE" gives "DE"); leave it out otherwise. Anything
other than two letters is refused with 422. It is not logged.

The SPOT frontend also sends `X-Spot-Log-Consent: yes|no`, whether the user agreed that what they
type is stored. This API logs no text either way, so it does not read the header.

Limits: `message` up to 2,000 characters, `history` up to 200 messages of up to 4,000 characters
each, with the roles `user` and `assistant` only, the whole request up to 256 kB. The model reads the latest 20 messages of
`history`, so a frontend with very long chats can drop the oldest ones before sending.

Response:

```jsonc
{
  "reply": "Bars within 50 m of a river in Cologne. I used 50 m for \"next to\".",
  "query": {
    "area": {"type": "area", "value": "Cologne"},
    "entities": [
      {"id": 0, "name": "bar", "type": "nwr"},
      {"id": 1, "name": "river", "type": "nwr"}
    ],
    "relations": [
      {"source": 0, "target": 1, "type": "distance", "value": "50 m"}
    ]
  },
  "query_yaml": "area:\n  type: area\n  value: Cologne\n...",
  "changed": true,       // false when the turn changed nothing (e.g. the user asked a question)
  "history": [ ... ],    // the history you sent, plus this turn; send it back next time
  "tool_calls": [        // what the model did, for a debug view; always [] unless SPOT_DEBUG=1
    {"name": "new_query", "ok": true, "message": "Started a new query with 2 entities and 1 relations.",
     "arguments": { ... }, "warnings": [], "notes": []}
  ],
  "model": "gpt-oss-120b",   // the language model that answered; show it next to the chat
  "refusal": null,       // set when the message was declined, see "Declined messages"
  "limitations": [],     // parts of the request the query cannot express, see "Limits"
  "tag_candidates": [],  // names that are not exact SPOT descriptors, see "Tag candidates"
  "focus": null          // a place the message only asks to look at ("show me Paris", "Gartenweg 12, Lindenfeld", "wo liegt 49.5, 8.1"): move the map there; the query is not changed
}
```

`query.area` is one of (the frontend turns each into the imr.v2 area of the same name and looks the
places up):

| `area` | meaning |
|---|---|
| `{"type": "bbox"}` | the visible map |
| `{"type": "area", "value": "Cologne"}` | a named place |
| `{"type": "circle", "value": "Hauptstraße 5, Bonn", "radius": "2 km"}` | everything within the radius of an address, coordinates (`"50.7374, 7.0982"`, latitude first) or a town |
| `{"type": "along", "value": "Erft", "radius": "300 m"}` | everything within the radius of a named road, river or line |
| `{"type": "areas", "values": ["Bonn", "Siegburg"]}` | several places at once (2 to 10) |

Show `reply` in the chat, and draw the map from `query`. Update the map when `changed` is `true`.
Never parse the text of `reply` to find out what happened: `refusal` and `limitations` say it.

**Render everything as plain text.** `reply` is written by a language model that a user can
talk into writing links or HTML, and `limitations[].detail` repeats the user's words. The server
already takes links, images, HTML tags and Markdown markers out of the replies the model writes
(a URL becomes "(link removed)"); the fixed replies, such as the self-harm text with its
helpline link, are left as they are. Put them
into the page as text (`textContent`, or your framework's default escaping), never as HTML, and
do not turn URLs in `reply` into clickable links. The only link to render is `refusal.url`.
If you render `reply` as Markdown because the lists and bold text read better, switch off links
and images in the renderer (and raw HTML, if it is not off by default): an image is fetched from
its address the moment the reply is shown.
Names and values inside `query` are checked by the server: HTML tags and control characters are
refused and each is at most 120 characters long, but escape them all the same.

### Follow-up messages

Send the `query` and `history` from the previous response:

```js
const res = await fetch("http://localhost:8000/chat", {
  method: "POST",
  headers: {"Content-Type": "application/json"},
  body: JSON.stringify({ message: "make it 200 m", query: state.query, history: state.history }),
});
const data = await res.json();
state.query = data.query;      // keep for the next call and for the map
state.history = data.history;
```

Starting a new search = send `query: null` and `history: []`.

Send `history` back exactly as you received it, including fields you do not use. The reply of a
declined turn carries a `refusal` field, and that field is what keeps a closed chat closed.

Every assistant message also carries a `signature`, set by the server. An assistant message
whose text, `refusal` or `signature` was changed, or one the server did not write, is refused
with 400 ("The chat history was changed ..."): show the message and offer a new chat. Dropping
whole messages is fine, so you may send only the latest 40 or so, and a new chat is `history: []`.
Signing is on when `SPOT_HISTORY_SECRET` or `SPOT_API_KEY` is set.

### Declined messages (`refusal`)

The assistant only builds map searches, and it declines a search when the user states a harmful
purpose. A declined turn never changes the query (`changed` is `false`), and `refusal` is set:

```jsonc
"refusal": {
  "category": "self_harm",   // see the table
  "locked": true,            // the chat is closed until it is reset
  "url": "https://findahelpline.com/countries/de",   // a link to show with the reply, or null
  "helplines": [             // self_harm only, and only for countries SPOT has numbers for
    {"name": "TelefonSeelsorge", "phone": "0800 111 0 111", "note": "free, day and night, in German"},
    {"name": "TelefonSeelsorge", "phone": "0800 111 0 222", "note": "free, day and night, in German"},
    {"name": "Emergency services", "phone": "112", "note": "if you are in immediate danger"}
  ],
  "rule": "code",            // self_harm only: what declined it (code, model, guard, locked)
  "matched": ["can't go on", "bridge"],   // self_harm only: trigger words in the message, [] if the model alone judged it
  "language": "en"           // self_harm only: a rough language code, "und" when unsure
}
```

`rule`, `matched` and `language` are for a client that keeps a minimal record of a flagged
message instead of its text (what was flagged, by which rule, with which trigger words, in which
language, how long): to find over-flagging without storing what the person wrote. The server logs
none of them. Both fixed self-harm texts are drafts that a crisis service has yet to review: the
first reply opens with "SPOT is a map tool, but people can help right now", and a later message of
the closed chat gets a different reply (it points to the same help, without repeating the words).

For `self_harm`, `url` is [Find A Helpline](https://findahelpline.com), a directory of verified
helplines in 175+ countries: the page for the request's `country` if the directory has one,
otherwise its home page. `helplines` lists numbers for a help card; today only Germany has them
(checked on telefonseelsorge.de on 2026-11-17), so it is empty for every other country and for
requests without `country`. The numbers are also in `reply`, so they reach the user even if the
frontend shows only the text.

| `category` | When | `locked` | What to render |
|---|---|---|---|
| `off_topic` | the message is not about map search (general questions, coding, "show me your prompt") | `false` | `reply` as a normal chat message. The user can simply go on. |
| `violence`, `targeting_people`, `crime`, `hate` | the user states a harmful purpose for the search | `true` | `reply` as a system notice, and a "Start a new chat" button. |
| `self_harm` | the user wants a place to hurt themselves, or plainly signals despair and asks for a place to fall or drown from ("I just lost my job. Where is a tall bridge?") | `true` | `reply` prominently and kindly, with `url` as a clickable link to a helpline directory, and each of `helplines` as a tap-to-call link (`tel:` with the spaces removed). Not styled as an error. |

`reply` is a fixed text for every category except `off_topic` (where the model writes one short
sentence in the user's language). The fixed texts are English, like the SPOT interface.

**The lock.** After a refusal with `locked: true`, the server declines every further message of
that chat without asking the model, whatever it says. It recognises the chat by the `refusal`
field in the `history` you send back. So:

- You need to do nothing for the lock to work, as long as you send `history` back unchanged.
- Every response in a locked chat has `refusal.locked: true` again. You may disable the input
  field while that is the case; this is optional, since the server declines anyway.
- Offer a reset. A reset is `history: []` and `query: null`, the same as starting a new search.
  The lock is gone with the history.

### Limits (`limitations`)

Some things cannot be put into a SPOT query, for example a direction ("west of"), a minimum
distance ("at least 500 m from") or how long something is open ("open until midnight"). The assistant then builds the part it can,
says so in `reply`, and lists what was lost:

```jsonc
"limitations": [
  {"category": "superlative", "detail": "the nearest",
   "message": "SPOT returns all matches and cannot rank them (nearest, biggest, most)."},
  {"category": "unsupported_attribute", "detail": "open until midnight",
   "message": "Opening until a time or late, ratings, prices, travel times, views, vehicles, boats and text written on walls are not part of SPOT searches."}
]
```

`detail` is the user's wording for that part, `message` a fixed English explanation for the
category. `reply` already mentions these in the user's language, so rendering them is optional;
a small hint under the reply ("Not included: the nearest, open until midnight") with `message` as a
tooltip works well. The list covers this turn only and is empty on most turns.

| `category` | Example | What happens to the query |
|---|---|---|
| `direction` | "west of", "behind" | becomes a plain distance |
| `area_position` | "on the outskirts of Lyon" | the whole place is searched |
| `arrangement` | "on the same street", "facing" | approximated by a short distance |
| `appearance` | shapes, "looks modern" | left out |
| `min_distance` | "at least 500 m from", "no supermarket nearby" | left out |
| `superlative` | "the nearest", "the biggest" | left out |
| `unsupported_attribute` | how long something is open, ratings, prices, travel time, views; vehicles and their colours, boats, text on walls or signs | left out |
| `too_many` | more than 5 objects, or more than 3 details on one object | built, but unreliable |
| `image` | "places that look like this photo" | the picture is not read; the rest is built |
| `area_too_large` | "all pharmacies in Europe" | not searched as asked; the user is told to choose a smaller area |
| `history` | "buildings here in 1900", "50 years ago" | the map as it is now |
| `external_data` | weather, air quality, population, traffic now, how busy or crowded, visitor numbers | left out; nothing is built when the message asks only for this |
| `live_events` | "concerts tonight", "events happening now" | left out; an event is not built as an object |
| `routing` | "how do I get from A to B", "the fastest route", "how long does it take" | left out; only objects at either end are built |

The last six are recorded by the service from the wording (the model is told in a note of the user turn only for such
a message; they are not in the system prompt or the tools). Such a message is answered with the limit, never declined
as off-topic (a harmful purpose stated in it is still declined).

New categories may be added to both tables; treat an unknown one like the generic case
(`refusal`: show `reply`; `limitations`: show `message`).

### curl

```bash
curl -s localhost:8000/chat -H 'Content-Type: application/json' \
  -d '{"message":"a bakery close to a tram stop in Freiburg"}' | jq .query_yaml -r
```

### Tag candidates (`tag_candidates`)

For each entity of `query` whose name is not an exact SPOT descriptor: what SPOT's tag search may
read it as, best first, with scores (0-1). SPOT searches for the first one; renaming the entity to
another candidate's `name` searches for that one. `close` counts the first candidates that score
within 5% of each other (1: the first is clearly ahead); the chat then asks the user which one is
meant. Empty when every name is a descriptor, the tag search cannot be reached, the turn was
declined, or the server runs with `SPOT_TAG_CANDIDATES=off`. Optional for a frontend, e.g. for
buttons that rename the entity.

```jsonc
"tag_candidates": [
  {"entity": 0, "name": "football field", "close": 2, "candidates": [
    {"name": "american football field", "score": 0.9364, "descriptors": ["american football field", "gridiron field"]},
    {"name": "football playing field", "score": 0.9227, "descriptors": ["soccer field", "football pitch"]}
  ]}
]
```

### Photo search (`image`, `image_objects`)

Only with `SPOT_IMAGE_UPLOAD=on` (default off: a request with `image` is a 400, `map_view` and
`image_objects` are ignored, and every answer is as before). Request fields:

- `image`: one photo, base64 JPEG, PNG or WebP (a `data:image/...;base64,` URL is fine), at most 8 MB as
  base64, at most 40 megapixels (a PNG or WebP 16: those are decoded at full size). It lives only in memory: turned upright, every metadata block dropped (EXIF with GPS: only the
  pixels are re-encoded), downscaled to 1,024 px, sent once to `SPOT_IMAGE_MODEL`. It is never stored,
  logged or sent back, and the chat never asks for it again.
- `map_view`: `[south, west, north, east]` of the map, the photo's area when the message and the query
  name none.
- `image_objects`: the objects of the answer, sent back with every later turn (like `search_result`).

The area of a photo: a place in the message ("a photo from Cologne"), else the query's area, else
`map_view`; with none the reply asks "Where roughly was this taken? A city or region is enough." and
searches nothing (`image_status: need_area`); the next message naming a place ("Cologne") makes the
search from the objects already seen. Above 10 km the reply suggests a smaller area (it searches anyway).
The counts that rank the objects come from SPOT's own query by default (`SPOT_IMAGE_COUNTS=query`: one search with a
set per object, a Python call in the same process, so it needs no outbound Overpass), or from `SPOT_IMAGE_OVERPASS_URL`
with `SPOT_IMAGE_COUNTS=overpass`; without an answer the objects are not ranked and the reply says so.

Answer fields: `image_objects` (`name`, a SPOT descriptor; `bundle`; `key`, one of the most
location-identifying; `in_search`) and `image_status` (`ok`, `need_area`, `nothing`, `limit`, `failed`,
`link`, `picks`; null on a normal turn). The reply offers the objects as chips. A turn whose
`image_objects` have `in_search` changed by the user's picks gets the search rebuilt from the picks, in the
same area (`picks`); any other follow-up is a normal chat turn, and the user's turn in `history` carries a
short note "(Photo attached. Recognised: ...)" so the model knows what was seen. Nano's scene sentence and
the text it read on signs go nowhere (they can hold a name or a plate).

The search is the image lab's fair rule: generic nouns dropped, the three rarest objects in the area (counts
from one Overpass call, at most 10 km around the area's centre), and only when they return more than 50, a
pair or triple of objects near each other. Without an Overpass answer: the first three objects, unranked.

A message with a link to an image file (a URL ending in .jpg, .jpeg, .png, .webp, .gif or .heic, a query
string allowed) gets "I can't open image links, but you can upload the photo with the attach button."
(`image_status: link`): the link is read as text only and never opened.

Limits: per user (`X-Spot-User`) 5 photos a day and 50 in 30 days, all users 500 a day or EUR 5 a day
(settings in the README). At a limit the reply says so and nothing is searched. The API's log line gets
`image=<status> objects=<n> in_search=<n> how=<rule|plain|picks|none> cost=<usd>`, counts only.

## POST /validate

Checks and normalises a query the user edited by hand (or in a graph editor), without calling the
model. Same input as `/chat` minus the message; returns `{"valid": true, "query": ..., "query_yaml": ...}`
or `{"valid": false, "error": "..."}`. Normalising means, for example, `"400 meters"` becomes
`"400 m"` and entity ids are renumbered. Use the returned `query` afterwards.

## GET /health

`{"status": "ok", "chat": "on", "model": "..."}` (the model's name is public: it is in every answer). With `SPOT_DEBUG=1` it also reports whether the LLM endpoint is
configured, the number of loaded descriptors and the tag search URL.

## Status codes

Every error has the same body, in the shape the other SPOT services use:

```jsonc
{"status": "error",
 "message": "Too many messages. Please wait a moment.",   // always one string, safe to show
 "detail": "Too many messages. Please wait a moment."}    // FastAPI's field: the same string, or a list of fields for 422
```

| Code | Meaning |
|---|---|
| 200 | fine |
| 400 | empty message, a `model` the server does not offer, the query you sent is invalid, or an assistant message in `history` was changed or not written by this server (`message` says what) |
| 401 | no valid service token (`Authorization: Bearer`) and no right `X-API-Key` |
| 411 | the request has no `Content-Length` header (browsers and HTTP libraries send it) |
| 413 | the request is larger than 256 kB (with photo search on, `/chat` takes up to 8 MB more) |
| 422 | a field has the wrong shape: a `history` role other than `user`/`assistant`, a message over 2,000 characters, a history message over 4,000, more than 200 history messages (`message` names the fields in one line, `detail` lists them) |
| 429 | too many messages from this user or client; the `Retry-After` header says how many seconds to wait |
| 502 | the language model could not be reached. `message` is a fixed sentence you can show; the reason is in the server log |
| 503 | the chat is switched off (`SPOT_CHAT_ENABLED=false`). `message` is a fixed sentence you can show; `/health` says `"chat": "off"`, so you can also hide the chat window |
| 504 | the turn took longer than `LLM_TURN_TIMEOUT`. `message` is a fixed sentence; nothing was changed |

On 429, 502 and 504, keep the user's message in the input field and let them send it again.

## Notes

- A turn takes a few seconds, since the model may call several tools. Allow at least 60 seconds
  of client timeout and show a typing indicator. A turn ends with a 504 after `LLM_TURN_TIMEOUT` (45 s by default; with `0`
  a turn has no upper limit of its own: up to 8 model calls of up to 120 seconds each).
- `query.entities[].id` is stable inside one query, and relations refer to those ids. After a
  deletion, entities are renumbered, so always redraw from the returned query.
- Cluster entities have `type: "cluster"` with `minPoints` and `maxDistance`.
- An entity may have `alternatives`, a list of other object names that count as the same entity ("a cafe or a bar":
  `name: cafe`, `alternatives: [bar]`); a client turns them into one `or` of the tag filters.
- A relation has `type` `distance` (with `value`), `contains` (source contains target) or `intersects` (the two
  meet or cross: a street and the river it crosses, two streets at a corner; no value).
- Finer terms (CAP-c8 to CAP-c14, all optional, the same names as in imr.v2): a distance relation may have `direction`
  (`north` ... `northwest`: the source lies in that compass direction of the target, within 45 degrees; a table term
  like "north of" sets it), `min_value` (at least that far apart), and any relation `negate` (no object of the target
  is in that relation to the source: "a hotel with no nightclub nearby"), `min_count` / `max_count` (at least / at most
  so many); an entity may have `size` (`min_area`, `max_area` as "1 ha", "5000 m2"; `min_length`, `max_length`) and `top`
  (`n`, `by` area / length / distance, `order`, `to` = an entity id for "nearest to"); an area of type `area` may have
  `part` (`north` ... `northwest`, `center`). Only a message with such wording gets these fields in the tools' schemas.
- Relative spatial terms ("next to") are converted into their distance; only the distance is in
  the query. Set `SPOT_INCLUDE_SPATIAL_TERM=1` to also get the wording.
- The query names objects and properties; it has no OSM tags. Turning it into the query the
  OSM query API runs (`nodes` with `filters`, `edges`) is a tag search lookup per name, which the
  SPOT frontend does itself (see the next section).

## Inside the SPOT frontend

How this API fits into the running SPOT system, from reading the SPOT repositories on
2026-10-12 (`dw-innovation/SPOT-frontend` and the three backend services; nothing was run).
The frontend's branch `feat/spot-chat-api` already calls `/chat`. As pushed on 2026-10-07 it
is an older build, written against this API as it was before `refusal`, `limitations` and the
limits existed. Newer frontend code for the current API exists but was not on GitHub when this
was written, so everything below that describes the chat branch, and above all the list at the
end, is a checklist to go through against the current frontend code, not a list of known bugs.

**The path of a message.** The browser never calls a backend. It posts to the frontend's own
route `/api/transformSentence`, which requires a signed-in user (NextAuth) and runs on the
frontend's server (Vercel). With `SPOT_CHAT_API` set, that route posts
`{message, query, history}` to `/chat` with the header `X-API-Key: $SPOT_CHAT_API_KEY`, and
otherwise forwards the sentence to the Central NLP API as before. So:

- `SPOT_API_KEY` is real protection here: it never reaches a browser. The user's session token
  is not sent to this API; checking it would mean sharing the frontend's `NEXTAUTH_SECRET`,
  with which it is encrypted.
- No browser calls this API, so CORS can be closed.
- Every request arrives from the frontend's server. The client address says nothing about the
  user, so the rate limit counts per `X-Spot-User` when that header comes with the key. The
  frontend already has the right value: `anonymizeUser(session)`, the pseudonym it sends to the
  NLP API as `username`. Without the header all users share one limit of 30 messages a minute.
- The route may run for 60 seconds (`maxDuration`); after that the platform ends it and the
  user sees "UnknownError". The API's default `LLM_TURN_TIMEOUT` of 45 makes a slow turn end
  with a 504 and a sentence instead, before the frontend's own abort at 50 s.
- The frontend does not send `model`; the server's `LLM_MODEL` decides.

**From `query` to the query that is run.** `/chat` returns objects and properties by name. The
frontend converts them (`src/lib/chatQuery.server.ts`): one tag search lookup per entity and
per property (`limit=1`), the same steps as `adopt_generation.py` in the NLP API, and returns
the result as `imr` next to the fields of `/chat`. `imr` is what the query panel edits and what
goes to the OSM query API (`/validate-spot-query`, then `/run-spot-query`). Two consequences:

- A name the tag search has nothing for fails the conversion with a 400 after `/chat` has
  answered, and the turn is lost. This API does not refuse such a name. It only tells the
  model when it does not find one: object names in its local table or the tag search, property
  names in its local table (`data/SPOT_OSM-tag-bundles.csv`, a copy of the tag list the tag search
  is filled from, `scripts/tag_list.py`), which can differ from what the
  tag search returns.
- `/validate` here and `/validate-spot-query` there check different things. Ours checks the
  chat query (names, distances, at most 5 objects, ids) and normalises it. Theirs checks the
  converted query against a JSON schema, and that every node has a filter, ids and names are
  unique, and no relation is doubled or points at itself. It accepts a query without nodes.

**State.** The frontend keeps `history` and the last `query` in memory (`useChatStore`); both
are gone on reload. Before each message it rebuilds `query` from its own query state, so
edits made in the query panel reach the model: entities, clusters and relations are taken from
the panel, properties from the last chat query while the entity still has the same name. This
API accepts that shape as it is (there is a test for it). `history` is sent back as received,
so the lock works without extra code. "New search" clears both, which is the reset.

Saved and shared sessions do not include the chat: they store the map, the converted query and
the first sentence, not `history`. A shared link therefore carries no conversation and no lock.

**Errors.** The frontend shows the `message` field of an error body, which is why every error
of this API has one. The chat branch reads `detail` as well, which still works.

**What is logged where.** This API logs no message text. On the frontend's `lodestar` branch
(27 Nov 2026) the frontend asks every user before the first message whether what they type may be
stored: with the agreement its request and error records in MongoDB hold the message and the
search, and the platform log the message; without it they hold no text. Matomo never gets the
message text (and is off until the user switches it on). Before, the route logged every chat
message to the platform log and sent it to Matomo for users who allowed analytics. The NLP API stores every sentence with its result and
the user name in MongoDB (`nlpRequests`); chat turns are stored nowhere in that form, which
matters if real conversations are to be labelled later.

**What the older chat branch lacked** (check each point against the current frontend code):

1. A declined or unanswered first message. The first sentence goes through the search steps:
   the (empty) query is converted, passes `/validate-spot-query`, and the area and search
   steps follow as for a real search. When `refusal` is set or `query.entities` is empty, show
   `reply` and stop there.
2. `refusal.url` is not rendered, so the self-harm reply has no clickable helpline link, and a
   locked chat looks like any other. See "Declined messages" for what to render. Newer than
   the branch: send `country` if it is known, and show `refusal.helplines` as tap-to-call links.
3. Replies are rendered as Markdown with clickable links and images. Switch both off (see
   "Render everything as plain text").
4. Send `X-Spot-User: anonymizeUser(session)` with the key (rate limit per user).
5. On 429, 502 and 504 the typed message is cleared from the input; keep it. A 401 from this
   API (wrong key) is turned into a 500, which is fine.
6. `history` grows without limit and is refused with 422 above 200 messages. Send the latest
   40 or so; the model reads 20.
7. `limitations` is not shown. Optional, since `reply` mentions them.
8. The README of the branch links this API as `dw-innovation/kid2-spot-chat`, a repository
   that does not exist yet.

**Deployment.** The three backend services run from the `docker-compose.yml` of
`dw-innovation/SPOT` (OSM query on port 3000, NLP on 4000, tag search on 5000); this API
is not in that file yet and would be a fourth service. Settings for it: `SPOT_API_KEY` (the
same value as `SPOT_CHAT_API_KEY` in the frontend), `LLM_TURN_TIMEOUT` (45 unless set),
`SPOT_CORS_ORIGINS` set to the frontend's address (any value other than `*` closes it, since
no browser calls this API), `SPOT_DEBUG` unset.

## Going public

What the server does on its own, and what the deployment has to add.

| Topic | In the server | To do when deploying |
|---|---|---|
| Who may call it | `SPOT_API_KEY` is checked if set. A key that ships in a browser frontend is readable by every visitor, so it only helps when the frontend's own backend calls this API, which is the case in SPOT. | Set `SPOT_API_KEY`. Set `SPOT_CORS_ORIGINS` to the frontend's origin(s) instead of `*` if browsers call the API directly; in SPOT they do not, so any value other than `*` closes it. The server logs a warning at start while either is open. |
| Request floods | `SPOT_RATE_LIMIT` per user (`X-Spot-User`, believed only together with the key) or else per client address, counted in memory per worker process. | Put a reverse proxy in front for TLS and a second, global limit. If browsers call the API directly, start uvicorn with `--forwarded-allow-ips=<proxy address>`, otherwise every user has the proxy's address and shares one limit. |
| Cost | Message, history and request size are capped; the client cannot pick a model outside `LLM_MODELS`. | Set a spending limit on the LLM account. |
| Forged history | Only `user` and `assistant` turns are accepted, and every assistant turn must carry the server's signature, so a client cannot invent one or remove a lock marker from one. A reply that copies the system prompt word for word, or names the internal tools, is replaced by an off-topic refusal. | Set `SPOT_API_KEY` (signing then uses a key derived from it) or `SPOT_HISTORY_SECRET`. A client can still drop the whole declined turn, which is the same as starting a new chat (accepted, see `docs/ROADMAP.md`, decision 3). |
| Kill switch | `SPOT_CHAT_ENABLED=false` makes `/chat` answer 503 with a fixed message; `/validate` keeps working. | Whoever owns the chat can set it and restart the service. |
| Second check | With `SPOT_GUARD_MODEL` set, a second model reads each turn after the response is sent and the log says whether it agrees (`guard outcome=... chat=... agree=...`). It never blocks and adds no wait, only one model call per turn. `guard_eval.py` scores a candidate model on the test sets. With `SPOT_GUARD_MODE=block` it reads the turn before the response instead and declines a turn the chat model answered when it names a harmful category (the reply and lock as for the chat model's own refusal); it adds its wait to the turn, and a failed or slow guard (`SPOT_GUARD_TIMEOUT`, 10 s) never blocks. | Off by default, and `log` by default. Whether it may block is still open (decision 4). |
| Internals | `/docs`, `tool_calls` and the details of `/health` are off unless `SPOT_DEBUG=1`. Errors of the LLM provider go to the log, not to the client. | Leave `SPOT_DEBUG` unset in production. |
| Logging | One line per `/chat` call on the logger `spot.api`: outcome (`ok`, a refusal category, `llm_error`, `timeout`, `rate_limited`, `forged_history`, `switched_off`), reported limits, number of tool calls, lengths and duration. No message text and no client address. | Collect the log and run `log_summary.py` over it once a week: it counts the outcomes per week and flags a category that has doubled. |
| Privacy | Nothing is stored by this server. | Every message, the chat history and the query are sent to the LLM provider behind `LLM_BASE_URL`, and object names go to the tag search. The privacy notice of the public site has to say so, and it depends on that provider's retention terms. |
