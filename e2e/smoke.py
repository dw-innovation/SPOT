"""Smoke test of the local stack: one sentence through each path, hop by hop.

    python3 e2e/smoke.py ["cafes within 200 m of a pharmacy in Bonn"] [--path oneshot|chat|both]

Every hop prints its HTTP status, time and a short summary, and the whole run is written to
$LODESTAR_WORK/e2e/smoke/<time>.json. Standard library only.

This is not the benchmark (that is `python -m e2e`, from session 3 on). Two hops are stand-ins
here: the chat path's names-to-tags conversion is a short Python port of the frontend's
chatQueryToSpotQuery (the harness runs the frontend's own code), and geocoding asks Nominatim
once per area name and caches the answer under $LODESTAR_WORK/e2e/geocode/.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORK = Path(os.getenv("LODESTAR_WORK", HERE.parents[2] / "Spot-Chatbot" / "data" / "work"))
NLP = "http://127.0.0.1:5812"
CHAT = "http://127.0.0.1:5813"
TAGS = "http://127.0.0.1:5810"
QUERY = "http://127.0.0.1:5811"
JWT_SECRET = os.getenv("LODESTAR_JWT_SECRET", "lodestar-local-only")
CHAT_KEY = os.getenv("LODESTAR_CHAT_KEY", "lodestar-local-only")
NOMINATIM = "https://nominatim.openstreetmap.org/search"
USER_AGENT = "spot-e2e/0.1"


def jwt_token() -> str:
    """An HS256 token for the query API (AUTH_ENABLED), signed with the local secret."""
    def b64(data: bytes) -> str:
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode()
    header = b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    payload = b64(json.dumps({"sub": "e2e-smoke", "exp": int(time.time()) + 600}).encode())
    signature = hmac.new(JWT_SECRET.encode(), f"{header}.{payload}".encode(), hashlib.sha256).digest()
    return f"{header}.{payload}.{b64(signature)}"


def call(method: str, url: str, body=None, headers=None, timeout=120):
    """(status, parsed body or text, seconds). Never raises for HTTP or network errors."""
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, method=method, headers={
        "Content-Type": "application/json", "User-Agent": USER_AGENT, **(headers or {})})
    start = time.monotonic()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status, raw = response.status, response.read()
    except urllib.error.HTTPError as error:
        status, raw = error.code, error.read()
    except Exception as error:  # timeouts, refused connections
        return 0, f"{type(error).__name__}: {error}", time.monotonic() - start
    seconds = time.monotonic() - start
    try:
        return status, json.loads(raw), seconds
    except ValueError:
        return status, raw.decode(errors="replace")[:500], seconds


class Run:
    def __init__(self, path: str):
        self.path, self.hops, self.ok = path, [], True

    def hop(self, name: str, status: int, output, seconds: float, summary: str, ok: bool | None = None):
        ok = (200 <= status < 300) if ok is None else ok
        self.ok &= ok
        self.hops.append({"hop": name, "status": status, "seconds": round(seconds, 3), "ok": ok,
                          "summary": summary, "output": output})
        print(f"  {'ok ' if ok else 'ERR'} {name:<10} {status:>3} {seconds:6.2f}s  {summary}")
        return ok


def geocode(name: str):
    """GeoJSON (Multi)Polygon of an area name: Nominatim once, then the cache."""
    cache = WORK / "e2e" / "geocode" / (hashlib.sha1(name.strip().lower().encode()).hexdigest() + ".json")
    if cache.exists():
        return 200, json.loads(cache.read_text()), 0.0, "cache"
    query = urllib.parse.urlencode({"q": name, "format": "jsonv2", "polygon_geojson": 1, "limit": 1})
    status, body, seconds = call("GET", f"{NOMINATIM}?{query}", timeout=30)
    time.sleep(1)  # Nominatim's usage policy: at most one request per second
    if status == 200 and isinstance(body, list) and body:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps({"query": name, "result": body[0]}))
        return status, {"query": name, "result": body[0]}, seconds, "nominatim"
    return status, body, seconds, "nominatim"


def area_hop(run: Run, area: dict) -> dict | None:
    name = area.get("value") or ""
    status, body, seconds, source = geocode(name)
    geometry = body.get("result", {}).get("geojson") if isinstance(body, dict) else None
    if not run.hop("geocode", status, {"source": source, "name": name,
                                       "osm": body.get("result", {}).get("osm_id") if isinstance(body, dict) else None},
                   seconds, f"'{name}' -> {geometry and geometry['type']} ({source})", ok=bool(geometry)):
        return None
    return {"type": "area", "value": name, "geometry": geometry}


def query_hops(run: Run, query: dict) -> None:
    auth = {"Authorization": f"Bearer {jwt_token()}"}
    status, body, seconds = call("POST", f"{QUERY}/validate-spot-query", query, auth)
    if not run.hop("validate", status, body, seconds, json.dumps(body)[:120]):
        return
    status, body, seconds = call("POST", f"{QUERY}/run-spot-query", query, auth, timeout=60)
    features = body.get("results", {}).get("features", []) if isinstance(body, dict) else []
    sets = {}
    for feature in features:
        key = feature.get("properties", {}).get("set_name", "?")
        sets[key] = sets.get(key, 0) + 1
    run.hop("run", status, {"features": len(features), "sets": sets}, seconds,
            f"{len(features)} features {sets}")


def oneshot(sentence: str) -> Run:
    run = Run("oneshot")
    print("one-shot path")
    status, body, seconds = call("POST", f"{NLP}/transform-sentence-to-imr", {
        "sentence": sentence, "model": "llmhub", "username": "e2e-smoke", "environment": "production"})
    imr = body.get("imr") if isinstance(body, dict) else None
    names = [node.get("name") for node in (imr or {}).get("nodes", [])]
    if not run.hop("nlp", status, body, seconds, f"nodes {names}", ok=status == 200 and bool(imr)):
        return run
    area = area_hop(run, imr.get("area", {}))
    if area:
        query_hops(run, {**imr, "area": area})
    return run


def search_tag(word: str):
    query = urllib.parse.urlencode({"word": word, "limit": 1, "detail": "false"})
    return call("GET", f"{TAGS}/search_osm_tag_v2?{query}")


def chat_to_spot_query(run: Run, chat_query: dict) -> dict | None:
    """The frontend's chatQueryToSpotQuery, reduced to what the smoke sentence needs."""
    nodes = []
    for entity in chat_query.get("entities", []):
        status, body, seconds = search_tag(entity["name"])
        imr = body[0].get("imr") if status == 200 and isinstance(body, list) and body else None
        if not run.hop("tagsearch", status, body[:1] if isinstance(body, list) else body, seconds,
                       f"'{entity['name']}' -> {json.dumps(imr)[:90]}", ok=bool(imr)):
            return None
        filters = imr if any("and" in f or "or" in f for f in imr) else [{"and": imr}]
        node = {"id": entity["id"], "name": entity["name"], "display_name": entity["name"], "filters": filters}
        if entity.get("type") == "cluster":
            node.update(type="cluster", minPoints=entity.get("minPoints", 2), maxDistance=entity.get("maxDistance", ""))
        else:
            node["type"] = "nwr"
        if entity.get("properties"):
            run.hop("convert", 0, entity, 0, "properties: not in this stand-in", ok=False)
            return None
        nodes.append(node)
    return {"area": chat_query.get("area", {}), "nodes": nodes, "edges": chat_query.get("relations") or []}


def chat(sentence: str) -> Run:
    run = Run("chat")
    print("chat path")
    status, body, seconds = call("POST", f"{CHAT}/chat", {"message": sentence}, {"X-API-Key": CHAT_KEY})
    query = body.get("query") if isinstance(body, dict) else None
    names = [e.get("name") for e in (query or {}).get("entities", [])]
    if not run.hop("chat", status, body, seconds, f"entities {names}; reply {str(body.get('reply', ''))[:60]!r}"
                   if isinstance(body, dict) else str(body)[:120], ok=status == 200 and bool(names)):
        return run
    spot_query = chat_to_spot_query(run, query)
    if spot_query is None:
        return run
    area = area_hop(run, spot_query["area"])
    if area:
        query_hops(run, {**spot_query, "area": area})
    return run


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("sentence", nargs="?", default="cafes within 200 m of a pharmacy in Bonn")
    parser.add_argument("--path", choices=["oneshot", "chat", "both"], default="both")
    args = parser.parse_args()
    print(f"sentence: {args.sentence}")
    runs = [f(args.sentence) for p, f in (("oneshot", oneshot), ("chat", chat)) if args.path in (p, "both")]
    out = WORK / "e2e" / "smoke" / time.strftime("%Y%m%d-%H%M%S.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"sentence": args.sentence, "runs": [r.__dict__ for r in runs]}, indent=1,
                              ensure_ascii=False))
    print(f"{'all hops answered' if all(r.ok for r in runs) else 'FAILED'}; written to {out}")
    return 0 if all(r.ok for r in runs) else 1


if __name__ == "__main__":
    sys.exit(main())
