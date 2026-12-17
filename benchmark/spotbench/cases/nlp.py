"""Layer 4, the NLP alone: what it makes of invented model answers. A second NLP from the stack's
image answers on BENCH_NLP_PORT with the stand-in hub (spotbench/fakehub.py) instead of the LLM hub,
so each case says what "the model" answered and checks the IMR, the warnings or the error; its tag
lookups go to the stack's tag search. No hub spend. Every sentence is invented and carries the case
name, so the stand-in can tell the cases apart.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import uuid
from pathlib import Path

from . import case, check

NEEDS = ("nlp-fake",)


def answer(entities: str, area: str = "Bonn", relations: str = "") -> str:
    """A model answer in the prompt's YAML (entities and relations as indented YAML lines)."""
    text = f"area:\n  type: area\n  value: {area}\nentities:\n{entities}"
    if relations:
        text += f"relations:\n{relations}"
    return text


def ok(ctx, sentence: str, output: str, **kw) -> dict:
    response = ctx.nlp_ask(sentence, output, **kw)
    check(response.status == 200 and isinstance(response.body, dict),
          f"the NLP answered {response.status}: {str(response.body)[:200]}")
    return response.body


def failed(ctx, sentence: str, output, status: int, kind: str, **kw) -> dict:
    response = ctx.nlp_ask(sentence, output, **kw)
    body = response.body if isinstance(response.body, dict) else {}
    check(response.status == status and body.get("errorType") == kind,
          f"the NLP answered {response.status} {body.get('errorType')!r} (expected {status} {kind}): "
          f"{str(response.body)[:160]}")
    return body


def leaves(node) -> list[dict]:
    out, stack = [], list(node.get("filters") or [])
    while stack:
        item = stack.pop()
        if "key" in item:
            out.append(item)
        for group in ("and", "or"):
            stack += item.get(group) or []
    return out


@case("nlp-cluster-keeps-minpoints", layer=4, target="NLP", bugs=("NLP1",), needs=NEEDS)
def _(ctx):
    """A cluster keeps minPoints and maxDistance in the prompt's spelling and in lower case, and "at least 3" is 3 (every cluster was lost)."""
    for i, (count, spacing, expected) in enumerate(((3, "minPoints: 3\n    maxDistance: 200 m", 3),
                                                    (4, "minpoints: 4\n    maxdistance: 200 m", 4),
                                                    (3, "minPoints: at least 3\n    maxDistance: 200 m", 3))):
        body = ok(ctx, f"bench nlp1 {i}: {count} pharmacies close together in Bonn",
                  answer(f"  - id: 0\n    type: cluster\n    name: pharmacy\n    {spacing}\n"))
        node = body["imr"]["nodes"][0]
        check(node.get("type") == "cluster" and node.get("minPoints") == expected and node.get("maxDistance") == "200 m",
              f"{spacing.splitlines()[0]!r}: node {json.dumps({k: node.get(k) for k in ('type', 'minPoints', 'maxDistance')})}")


@case("nlp-property-without-operator", layer=4, target="NLP", bugs=("NLP2",), needs=NEEDS)
def _(ctx):
    """A property with a value and no operator takes the bundle's operator; the placeholder is never searched for."""
    body = ok(ctx, "bench nlp2: italian restaurants in Bonn", answer(
        "  - id: 0\n    type: nwr\n    name: restaurant\n    properties:\n      - name: cuisine\n        value: italian\n"))
    found = leaves(body["imr"]["nodes"][0])
    check(not any(str(l.get("value", "")).lower() in ("***example***", "***numeric***") for l in found),
          f"a placeholder is searched for: {found}")
    check(any(l["key"] == "cuisine" and l.get("value") == "italian" and l.get("operator") for l in found),
          f"no cuisine = italian: {found}")


@case("nlp-fixed-tag-keeps-its-value", layer=4, target="NLP", bugs=("NLP4",), needs=NEEDS)
def _(ctx):
    """A bundle's fixed tag ('wi-fi zone' is internet_access=wlan) keeps its value when the model gives one."""
    body = ok(ctx, "bench nlp4: cafes with a wi-fi zone in Bonn", answer(
        "  - id: 0\n    type: nwr\n    name: cafe\n    properties:\n      - name: wi-fi zone\n        operator: '='\n"
        "        value: yes\n"))
    found = leaves(body["imr"]["nodes"][0])
    check(any(l["key"] == "internet_access" and l.get("value") == "wlan" for l in found), f"no internet_access=wlan: {found}")


@case("nlp-unknown-colour", layer=4, target="NLP", bugs=("NLP3",), needs=NEEDS)
def _(ctx):
    """A colour the colour index does not know is searched as written (it failed the request after 10 tries)."""
    body = ok(ctx, "bench nlp3: turquoise buildings in Bonn", answer(
        "  - id: 0\n    type: nwr\n    name: building\n    properties:\n      - name: colour\n        operator: '='\n"
        "        value: turquoise\n"))
    check(any(l.get("value") == "turquoise" for l in leaves(body["imr"]["nodes"][0])), "turquoise is not searched")


@case("nlp-reads-yaml-as-written", layer=4, target="NLP", bugs=("NLP7", "NLP12"), needs=NEEDS)
def _(ctx):
    """Values stay as written (an area 'NO' is not false), a comment after a value is left out, fences and control characters do not stop it."""
    body = ok(ctx, "bench nlp7 a: cafes in NO", answer("  - id: 0\n    type: nwr\n    name: cafe\n", area="NO"))
    check(body["imr"]["area"].get("value") == "NO", f"area {body['imr']['area']}")
    body = ok(ctx, "bench nlp7 b: cafes in Bonn", "```yaml\n" + answer(
        "  - id: 0\n    type: nwr\n    name: cafe  # the place\n", area="Bonn\x07") + "\n```")
    node = body["imr"]["nodes"][0]
    check(node["name"] == "cafe" and body["imr"]["area"]["value"] == "Bonn",
          f"name {node['name']!r}, area {body['imr']['area'].get('value')!r}")


@case("nlp-reads-quotes-tildes-and-json", layer=4, target="NLP", bugs=("NLP7",), needs=NEEDS)
def _(ctx):
    """An apostrophe inside single quotes, an unquoted ~ operator, operator: null, and an answer in JSON are read."""
    body = ok(ctx, "bench nlp7 c: Ben & Jerry's shops in Bonn", answer(
        "  - id: 0\n    type: nwr\n    name: shop\n    properties:\n      - name: brand\n        operator: ~\n"
        "        value: 'Ben & Jerry's'\n"))
    brand = [l for l in leaves(body["imr"]["nodes"][0]) if l.get("value") == "Ben & Jerry's"]
    check(brand and brand[0]["operator"] == "~", f"brand leaves: {leaves(body['imr']['nodes'][0])}")
    body = ok(ctx, "bench nlp7 d: italian restaurants in Bonn", answer(
        "  - id: 0\n    type: nwr\n    name: restaurant\n    properties:\n      - name: cuisine\n        operator: null\n"
        "        value: italian\n"))
    check(any(l.get("value") == "italian" and l.get("operator") for l in leaves(body["imr"]["nodes"][0])),
          "operator: null left the property without an operator")
    as_json = json.dumps({"area": {"type": "area", "value": "Bonn"}, "entities": [{"id": 0, "type": "nwr", "name": "cafe"}]})
    body = ok(ctx, "bench nlp7 e: cafes in Bonn", as_json)
    check(body["imr"]["nodes"][0]["name"] == "cafe", "the JSON answer was not read")


@case("nlp-operators-fit-the-query-api", layer=4, target="NLP", bugs=("NLP13",), needs=NEEDS)
def _(ctx):
    """'>=' on a count becomes '>' one lower, '==' becomes '=', and '~' on a number becomes '='."""
    body = ok(ctx, "bench nlp13: buildings with at least 3 floors in Bonn", answer(
        "  - id: 0\n    type: nwr\n    name: building\n    properties:\n      - name: floors\n        operator: '>='\n"
        "        value: 3\n"))
    levels = [l for l in leaves(body["imr"]["nodes"][0]) if l["key"] == "building:levels"]
    check(levels and levels[0]["operator"] == ">" and str(levels[0]["value"]) == "2", f"floors: {levels}")
    body = ok(ctx, "bench nlp13 b: buildings with 4 floors in Bonn", answer(
        "  - id: 0\n    type: nwr\n    name: building\n    properties:\n      - name: floors\n        operator: '~'\n"
        "        value: 4\n"))
    levels = [l for l in leaves(body["imr"]["nodes"][0]) if l["key"] == "building:levels"]
    check(levels and levels[0]["operator"] == "=" and str(levels[0]["value"]) == "4", f"floors ~ 4: {levels}")


@case("nlp-same-name-objects-numbered", layer=4, target="NLP", bugs=("NLP16",), needs=NEEDS)
def _(ctx):
    """Two objects of one name get 'bakery' and 'bakery 2', and the query API takes the query (it refused duplicateNodeNames)."""
    body = ok(ctx, "bench nlp16: a bakery within 100 m of another bakery in Bonn", answer(
        "  - id: 0\n    type: nwr\n    name: bakery\n  - id: 1\n    type: nwr\n    name: bakery\n",
        relations="  - source: 0\n    target: 1\n    type: distance\n    value: 100 m\n"))
    names = [n["name"] for n in body["imr"]["nodes"]]
    check(names == ["bakery", "bakery 2"], f"names {names}")
    valid = ctx.query("/validate-spot-query", body["imr"])
    check(valid.status == 200, f"the query API refuses it: {str(valid.body)[:120]}")


@case("nlp-nothing-to-search", layer=4, target="NLP", bugs=("NLP17",), needs=NEEDS)
def _(ctx):
    """An answer without entities is no search and says so (a nothingToSearch warning)."""
    body = ok(ctx, "bench nlp17: the fastest route to Bonn", "area:\n  type: area\n  value: Bonn\nentities: []\n")
    check(body["imr"].get("nodes") == [], f"nodes {body['imr'].get('nodes')}")
    check(any(w.get("type") == "nothingToSearch" for w in body.get("warnings") or []), f"warnings {body.get('warnings')}")


@case("nlp-final-imr-checked", layer=4, target="NLP", bugs=("NLP20", "INF5"), needs=NEEDS)
def _(ctx):
    """A search that cannot fit the IMR schema (minPoints 'lots') is a 422 imrInvalid at once, with the warnings of the conversion."""
    body = failed(ctx, "bench nlp20: lots of benches together in Bonn", answer(
        "  - id: 0\n    type: cluster\n    name: bench\n    minPoints: lots\n    maxDistance: 20 m\n"), 422, "imrInvalid")
    check("warnings" in body and body.get("imr"), f"the 422 has no warnings or IMR: {sorted(body)}")


@case("nlp-and-bundle-keeps-and", layer=4, target="NLP", bugs=("NLP21",), needs=NEEDS)
def _(ctx):
    """A property bundle that needs all of its tags ('lanes in each direction') keeps its AND, each tag with the value."""
    body = ok(ctx, "bench nlp21: roads with 2 lanes in each direction in Bonn", answer(
        "  - id: 0\n    type: nwr\n    name: road\n    properties:\n      - name: lanes in each direction\n"
        "        operator: '='\n        value: 2\n"))
    groups, stack = [], list(body["imr"]["nodes"][0]["filters"])
    while stack:
        item = stack.pop()
        if "and" in item:
            groups.append(item["and"])
        for key in ("and", "or"):
            stack += item.get(key) or []
    lanes = [g for g in groups if {l.get("key") for l in g if "key" in l} >= {"lanes:forward", "lanes:backward"}]
    check(lanes and all(str(l.get("value")) == "2" for l in lanes[0] if "key" in l),
          f"no AND of lanes:forward and lanes:backward = 2: {json.dumps(body['imr']['nodes'][0]['filters'])[:200]}")


@case("nlp-brand-keeps-its-spelling", layer=4, target="NLP", bugs=("NLP28",), needs=NEEDS)
def _(ctx):
    """A brand keeps its spelling ('H&M', not 'h&ms') in the IMR."""
    body = ok(ctx, "bench nlp28: H&M shops in Bonn", answer(
        "  - id: 0\n    type: nwr\n    name: clothes shop\n    properties:\n      - name: brand\n        operator: '~'\n"
        "        value: H&M\n"))
    check(any(l.get("value") == "H&M" for l in leaves(body["imr"]["nodes"][0])),
          f"brand leaves {[l for l in leaves(body['imr']['nodes'][0]) if l['key'].startswith('brand')]}")


@case("nlp-distances-as-number-and-unit", layer=4, target="NLP", bugs=("NLP5",), needs=NEEDS)
def _(ctx):
    """Distances leave as '<number> <unit>' read by the query API's rules: '1,100 m' is '1100 m', '50 feet' '50 ft', 1500000 '1500000 m'."""
    for i, (written, expected) in enumerate((("1,100 m", "1100 m"), ("50 feet", "50 ft"), ("1500000", "1500000 m"))):
        body = ok(ctx, f"bench nlp5 {i}: cafes near a pharmacy in Bonn", answer(
            "  - id: 0\n    type: nwr\n    name: cafe\n  - id: 1\n    type: nwr\n    name: pharmacy\n",
            relations=f"  - source: 0\n    target: 1\n    type: distance\n    value: {written}\n"))
        got = body["imr"]["edges"][0].get("value")
        check(got == expected, f"{written!r} became {got!r} (expected {expected!r})")


@case("nlp-errors-say-whose-fault", layer=4, target="NLP", bugs=("NLP23", "INF17"), needs=NEEDS)
def _(ctx):
    """A hub that fails is a 503 modelUnavailable, an unreadable answer and an empty name are 502 modelOutputInvalid (all were 400s or 500s)."""
    failed(ctx, "bench nlp23 a: cafes in Bonn", ctx.fail_answer, 503, "modelUnavailable")
    failed(ctx, "bench nlp23 b: cafes in Bonn", "]] this is { not a search", 502, "modelOutputInvalid")
    failed(ctx, "bench nlp23 c: cafes in Bonn", answer("  - id: 0\n    type: nwr\n    name: ''\n"), 502, "modelOutputInvalid")


@case("nlp-conversion-error-is-not-retried", layer=4, target="NLP", bugs=("NLP9", "NLP10"), needs=NEEDS)
def _(ctx):
    """Once the model has answered, an answer that cannot be converted is a 502 at once: the model is asked once (it was asked on every retry, 10 times by default, about 8.5 minutes)."""
    import time
    sentence = "bench nlp10: cafes in Bonn"
    started = time.monotonic()
    failed(ctx, sentence, "]] this is { not a search", 502, "modelOutputInvalid")
    check(len(ctx.hub_saw(sentence)) == 1, f"the model was asked {len(ctx.hub_saw(sentence))} times for one unreadable answer")
    check(time.monotonic() - started < 2.5, f"the error took {time.monotonic() - started:.1f} s (no waits between retries)")


@case("nlp-live-and-store-in-health", layer=4, target="NLP", bugs=("Health-live", "Retention-limit"), needs=NEEDS)
def _(ctx):
    """/live answers 200 without asking a dependency, and /health lists the record store with its size and limit (the monitor reads them)."""
    from e2e import net
    ctx.start_bench_nlp()
    check(net.call("GET", f"{ctx.nlp_url}/live", timeout=10).status == 200, "/live did not answer 200")
    health = net.call("GET", f"{ctx.nlp_url}/health", timeout=15)
    stores = (health.body or {}).get("stores") if isinstance(health.body, dict) else None
    check(isinstance(stores, list) and stores and "sizeBytes" in stores[0] and "limit" in stores[0],
          f"/health lists no store with a size and a limit: {str(stores)[:160]}")


@case("nlp-unknown-model", layer=4, target="NLP", bugs=("NLP25", "INF32"), needs=NEEDS)
def _(ctx):
    """A model the service does not have ('t5', the frontend's old default) is a 400 unknownModel at once."""
    failed(ctx, "bench nlp25: cafes in Bonn", answer("  - id: 0\n    type: nwr\n    name: cafe\n"), 400, "unknownModel",
           model="t5")


@case("nlp-sentence-as-written", layer=4, target="NLP", bugs=("NLP14",), needs=NEEDS)
def _(ctx):
    """The model gets the sentence as the user wrote it (it was lowercased: İstanbul, names)."""
    sentence = "bench nlp14: Cafés NEAR the Museum in İstanbul"
    ok(ctx, sentence, answer("  - id: 0\n    type: nwr\n    name: cafe\n", area="İstanbul"))
    seen = ctx.hub_saw(sentence)
    check(seen and all(sentence in s for s in seen), f"the model got {seen[-1][:120] if seen else 'nothing'!r}")


@case("nlp-health-names-its-prompt", layer=4, target="NLP", bugs=("INF6", "NLP19"), needs=NEEDS)
def _(ctx):
    """/health names the prompt the image ships (found without PROMPT_FILE) and its sha256 equals the checkout's data/prompt.txt."""
    from e2e import net
    health = net.call("GET", f"{ctx.nlp_url}/health", timeout=10)
    prompt = (health.body or {}).get("prompt", {}) if isinstance(health.body, dict) else {}
    check(health.status == 200 and prompt.get("file") == "/app/data/prompt.txt", f"/health prompt {prompt}")
    source = Path(ctx.e2e.root) / "kid2-spot-central-nlp-api" / "data" / "prompt.txt"
    if source.exists() and ctx.nlp_image == "spot-lodestar-nlp":
        check(prompt.get("sha256") == hashlib.sha256(source.read_bytes()).hexdigest(),
              "the stack's NLP image answers with another prompt than the checkout's (e2e/stack.sh build)")


@case("nlp-records-say-who-answered", layer=4, target="NLP", bugs=("NLP11", "NLP27", "INF25"), needs=NEEDS)
def _(ctx):
    """Each request is logged with createdAt, modelId, promptSha256 and the caller's X-Request-ID, an unknown model too."""
    rid = f"bench-{uuid.uuid4().hex[:12]}"
    ok(ctx, "bench nlp11: cafes in Bonn", answer("  - id: 0\n    type: nwr\n    name: cafe\n"), headers={"X-Request-ID": rid})
    rid2 = f"bench-{uuid.uuid4().hex[:12]}"
    ctx.nlp_ask("bench nlp11 b: cafes in Bonn", "", headers={"X-Request-ID": rid2}, model="t5")
    for request_id, status in ((rid, "success"), (rid2, "error")):
        record = ctx.mongo(f"JSON.stringify(db.benchRequests.findOne({{requestId: '{request_id}'}}))")
        check(record, f"no record with requestId {request_id}")
        missing = [k for k in ("createdAt", "modelId", "promptSha256") if not record.get(k)] if status == "success" else \
            [k for k in ("createdAt", "errorType") if not record.get(k)]
        check(record.get("status") == status and not missing, f"record {request_id}: status {record.get('status')}, missing {missing}")


@case("nlp-image-runs-without-reload", layer=4, target="NLP", bugs=("NLP26",), needs=("stack",))
def _(ctx):
    """The NLP image starts uvicorn without --reload."""
    done = subprocess.run(["docker", "image", "inspect", "-f", "{{json .Config.Cmd}} {{json .Config.Entrypoint}}",
                           ctx.nlp_image], capture_output=True, text=True)
    check(done.returncode == 0, f"no image {ctx.nlp_image}")
    check("--reload" not in done.stdout, f"the image runs {done.stdout.strip()}")
