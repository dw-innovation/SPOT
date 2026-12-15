"""Layer 4, session 19: who may call the services (the service token, ports on loopback, Elasticsearch
with a login), the size limit of the search area, and what the NLP refuses before the model."""

from __future__ import annotations

import subprocess
import time

from e2e import net, service_auth

from . import case, check
from .query_api import cafes_near_pharmacies, imr, leaf, nwr

NEEDS = ("stack",)
SENTENCE = {"sentence": "cafes in Bonn", "model": "llmhub", "username": "bench", "environment": "production"}


def routes(ctx):
    """(label, method, url, body) of one route of each service that needs the token."""
    return (
        ("query API", "POST", f"{ctx.e2e.query}/validate-spot-query", imr([nwr(0, "cafe", leaf("amenity", "cafe"))])),
        ("tag search", "GET", f"{ctx.e2e.tagsearch}/search_osm_tag_v2?word=cafe", None),
        ("NLP", "POST", f"{ctx.e2e.nlp}/transform-sentence-to-imr", {**SENTENCE, "sentence": "x" * 5000}),
        ("chat", "POST", f"{ctx.e2e.chat}/validate", {"query": {"area": {"type": "area", "value": "Bonn"}, "entities": []}}),
    )


@case("service-token-on-every-route", layer=4, target="stack", bugs=("FE1", "QA5", "NLP6", "TS10"), needs=NEEDS)
def _(ctx):
    """No token, a wrong, an expired and a forged token are a 401 on every service; /health needs none."""
    secret = net.service_secret()
    bad = {"nonsense": "Bearer nonsense",
           "another secret": "Bearer " + service_auth.mint("another-secret-0123456789", "frontend"),
           "expired": "Bearer " + service_auth.mint(secret, "frontend", ttl=10, now=time.time() - 100)}
    for label, method, url, body in routes(ctx):
        answer = net.call(method, url, body, timeout=20, auth=False)
        check(answer.status == 401, f"{label} without a token: {answer.status} {str(answer.body)[:100]}")
        for name, header in bad.items():
            answer = net.call(method, url, body, {"Authorization": header}, timeout=20, auth=False)
            check(answer.status == 401, f"{label} with a {name} token: {answer.status}")
    for label, url in (("query API", ctx.e2e.query), ("tag search", ctx.e2e.tagsearch), ("NLP", ctx.e2e.nlp),
                       ("chat", ctx.e2e.chat)):
        answer = net.call("GET", f"{url}/health", timeout=20, auth=False)
        check(answer.status == 200, f"{label} /health without a token: {answer.status}")


@case("service-token-monitor-scope", layer=4, target="stack", bugs=("FE1",), needs=NEEDS)
def _(ctx):
    """A monitor token (read-only scope, the monitor's name) is accepted by every service."""
    token = {"Authorization": "Bearer " + service_auth.mint(net.service_secret(), "monitor", "monitor", 3600)}
    answer = net.call("GET", f"{ctx.e2e.tagsearch}/search_osm_tag_v2?word=cafe", headers=token, timeout=30, auth=False)
    check(answer.status == 200, f"tag search: {answer.status}")
    answer = net.call("POST", f"{ctx.e2e.query}/validate-spot-query", imr([nwr(0, "cafe", leaf("amenity", "cafe"))]),
                      token, timeout=30, auth=False)
    check(answer.status == 200, f"query API: {answer.status}")
    answer = net.call("POST", f"{ctx.e2e.nlp}/transform-sentence-to-imr", {**SENTENCE, "sentence": "x" * 5000},
                      token, timeout=30, auth=False)
    check(answer.status == 400, f"NLP (a too long sentence reaches the route): {answer.status}")


@case("ports-on-loopback-and-elasticsearch-login", layer=4, target="stack", bugs=("QA5", "INF9", "INF8"), needs=NEEDS)
def _(ctx):
    """No port of the stack listens on every interface; Elasticsearch asks for a login."""
    listening = subprocess.run(["ss", "-ltnH"], capture_output=True, text=True).stdout.splitlines()
    ports = {"55433", "9202", "9302", "27018", "5810", "5811", "5812", "5813"}
    loopback = ("127.0.0.1", "[::ffff:127.0.0.1]", "[::1]")
    open_to_all = [line.split()[3] for line in listening
                   if line.split()[3].rsplit(":", 1)[-1] in ports and line.split()[3].rsplit(":", 1)[0] not in loopback]
    check(not open_to_all, f"listening beyond loopback: {open_to_all}")
    answer = net.call("GET", "http://127.0.0.1:9202/", timeout=10, auth=False)
    check(answer.status == 401, f"Elasticsearch without a login: {answer.status}")


BOWTIE = {"type": "Polygon", "coordinates": [[[0, 0], [30, 30], [30, 0], [0, 30], [0, 0]]]}
LINE = {"type": "LineString", "coordinates": [[-170, 0], [170, 0]]}


def area(geometry):
    return {"type": "area", "value": "Invented", "geometry": geometry}


@case("area-limit-holds", layer=4, target="query API", bugs=("QA4",), needs=NEEDS)
def _(ctx):
    """A bow-tie outline is measured by the surface it covers (above the cap: refused, or since CAP-c3 counted
    first, which the answer says), a line is no area, and /get-pg-query has the limit too."""
    cafes = [nwr(0, "cafe", leaf("amenity", "cafe"))]
    answer = ctx.query("/run-spot-query", imr(cafes, area=area(BOWTIE)))
    check(over_the_cap(answer), f"a bow-tie: {answer.status} {str(answer.body)[:120]}")
    answer = ctx.query("/run-spot-query", imr(cafes, area=area(LINE)))
    check(answer.status == 422 and answer.body.get("errorType") == "areaInvalid", f"a line: {answer.status} {str(answer.body)[:120]}")
    benches = [nwr(0, "bench", leaf("amenity", "bench"))]   # more than AREA_COUNT_LIMIT: refused after counting too
    answer = ctx.query("/get-pg-query", imr(benches, bbox=[-170, -80, 170, 80]))
    check(answer.status == 422 and "areaExceedsLimit" in str(answer.body), f"/get-pg-query: {answer.status} {str(answer.body)[:120]}")


def over_the_cap(answer) -> bool:
    """Measured above MAX_AREA: the 422 areaExceedsLimit, or (CAP-c3, counting first) a search that says it was counted."""
    body = answer.body if isinstance(answer.body, dict) else {}
    return (answer.status == 422 and "areaExceedsLimit" in str(body)) or (answer.status == 200 and "counted" in body)


@case("date-line-box-of-no-width", layer=4, target="query API", bugs=("QA10",), needs=NEEDS)
def _(ctx):
    """A box with both edges on the date line is refused, not read as the whole width (it searched the world)."""
    answer = ctx.query("/run-spot-query", imr([nwr(0, "cafe", leaf("amenity", "cafe"))], bbox=[180, 0, 180, 10]))
    check(answer.status == 422 and "no width" in str(answer.body), f"{answer.status} {str(answer.body)[:140]}")


@case("nlp-input-caps", layer=4, target="NLP", bugs=("NLP15",), needs=NEEDS)
def _(ctx):
    """A sentence over 2,000 characters, or a user name over 128, is a 400 invalidInput before the model."""
    for body in ({**SENTENCE, "sentence": "x" * 2001}, {**SENTENCE, "username": "u" * 129}):
        answer = net.call("POST", f"{ctx.e2e.nlp}/transform-sentence-to-imr", body, timeout=30)
        check(answer.status == 400 and answer.body.get("errorType") == "invalidInput", f"{answer.status} {str(answer.body)[:100]}")
    answer = net.call("POST", f"{ctx.e2e.nlp}/transform-sentence-to-imr", {**SENTENCE, "model": "t5"}, timeout=30)
    check(answer.status == 400 and answer.body.get("errorType") == "unknownModel", f"an unknown model: {answer.status}")
