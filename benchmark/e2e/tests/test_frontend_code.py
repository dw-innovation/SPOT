"""The frontend's own conversion code through the Node bridge, against an invented tag search.

Needs Docker with the frontend's node image (or LODESTAR_NODE pointing at node 22+) and the
frontend checkout next to this repository; skipped otherwise.
"""

import http.server
import json
import shutil
import subprocess
import threading
import urllib.parse

import pytest

from e2e.config import load_settings
from e2e.frontend import FrontendBridge

TAGS = {
    "cafe": [{"imr": [{"or": [{"key": "amenity", "operator": "=", "value": "cafe"}]}]}],
    "brand:Invented Coffee": [{"imr": [{"or": [{"key": "amenity", "operator": "=", "value": "cafe"},
                                               {"key": "brand", "operator": "~", "value": "***example***"}]}]}],
    "colour": [{"imr": [{"or": [{"key": "colour", "operator": "=", "value": "***any***"},
                                {"key": "building:colour", "operator": "=", "value": "***any***"}]}]}],
}


class TagSearch(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        word = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)["word"][0]
        body = json.dumps(TAGS.get(word, [])).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def node_available(settings) -> bool:
    if not (settings.frontend / "src" / "lib" / "chatQuery.server.ts").exists():
        return False
    if not (settings.frontend / "node_modules" / "typescript").exists():
        return False
    if settings.node != "docker":
        return shutil.which(settings.node) is not None
    if not shutil.which("docker"):
        return False
    image = subprocess.run(["docker", "image", "inspect", settings.node_image], capture_output=True)
    return image.returncode == 0


@pytest.fixture(scope="module")
def bridge():
    settings = load_settings()
    if not node_available(settings):
        pytest.skip("no frontend checkout with node_modules, or no node image")
    server = http.server.HTTPServer(("127.0.0.1", 0), TagSearch)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    settings.tagsearch = f"http://127.0.0.1:{server.server_address[1]}"
    with FrontendBridge(settings, timeout=60) as running:
        yield running
    server.shutdown()


def test_convert_runs_the_frontend_code(bridge):
    query = {"area": {"type": "area", "value": "Bonn"},
             "entities": [{"id": 0, "name": "cafe", "type": "nwr"},
                          {"id": 1, "name": "brand:Invented Coffee", "type": "cluster", "minPoints": 3},
                          {"id": 2, "name": "cafe", "properties": [{"name": "colour", "operator": "=", "value": "red"}]}],
             "relations": [{"source": 0, "target": 1, "type": "distance", "value": "100 m"}]}
    answer, _ = bridge.request("convert", "rid-1", query=query)
    assert answer["ok"], answer
    imr = answer["result"]
    assert imr["area"] == {"type": "area", "value": "Bonn"}
    cafe, brand, red = imr["nodes"]
    assert cafe["display_name"] == "cafes" and cafe["filters"] == [{"or": [{"key": "amenity", "operator": "=", "value": "cafe"}]}]
    assert brand["type"] == "cluster" and brand["minPoints"] == 3 and brand["maxDistance"] == ""
    assert {"key": "brand", "operator": "~", "value": "Invented Coffee"} in brand["filters"][0]["or"]
    # a colour property expands to every OSM value of the colour bundle, on each colour key
    values = {f["value"] for f in red["filters"][0]["and"][1]["or"]}
    assert {"red", "maroon"} <= values
    assert imr["edges"] == query["relations"]
    assert [f["status"] for f in answer["fetches"]] == [200, 200, 200, 200]
    assert all("word=" in f["url"] for f in answer["fetches"])


def test_conversion_error_is_a_400_like_the_route(bridge):
    answer, _ = bridge.request("convert", "rid-2", query={"area": {"type": "area", "value": "Bonn"},
                                                          "entities": [{"id": 0, "name": "invented thing"}]})
    assert not answer["ok"]
    assert answer["errorClass"] == "ChatQueryConversionError" and answer["httpStatus"] == 400
    assert "invented thing" in answer["error"]


def test_sync_and_merge(bridge):
    chat_query = {"area": {"type": "area", "value": "Bonn"},
                  "entities": [{"id": 0, "name": "cafe", "type": "nwr",
                                "properties": [{"name": "outdoor seating"}]}], "relations": []}
    spot_query = {"area": {"type": "area", "value": "Bonn, Germany", "geometry": {"type": "Polygon", "coordinates": []}},
                  "nodes": [{"id": 0, "name": "cafe", "type": "nwr", "filters": []}], "edges": []}
    answer, _ = bridge.request("sync", None, chatQuery=chat_query, spotQuery=spot_query)
    assert answer["ok"] and answer["result"] == chat_query  # same area type: the chat's own area value stays
    received = {**chat_query, "entities": chat_query["entities"] + [{"id": 1, "name": "park", "type": "nwr"}]}
    imr = {"area": {"type": "area", "value": "Bonn"}, "edges": [],
           "nodes": [{"id": 0, "name": "cafe", "type": "nwr", "filters": ["new"]},
                     {"id": 1, "name": "park", "type": "nwr", "filters": ["park"]}]}
    answer, _ = bridge.request("merge", None, current=spot_query, sent=chat_query, received=received, imr=imr)
    merged = answer["result"]
    assert answer["ok"] and merged["areaChanged"] is False
    assert merged["spotQuery"]["area"] == spot_query["area"]           # the selected outline stays
    assert merged["spotQuery"]["nodes"][0] == spot_query["nodes"][0]   # an unchanged entity keeps its node
    assert merged["spotQuery"]["nodes"][1]["filters"] == ["park"]


def test_merge_after_an_empty_first_answer_picks_the_area(bridge):
    # the chat's first answer had no entities: nothing was searched, no outline was picked
    empty = {"area": {"type": "area", "value": "Bonn"}, "entities": [], "relations": []}
    current = {"area": {"type": "area", "value": "Bonn"}, "nodes": [], "edges": []}
    received = {**empty, "entities": [{"id": 0, "name": "cafe", "type": "nwr"}]}
    imr = {"area": {"type": "area", "value": "Bonn"}, "edges": [],
           "nodes": [{"id": 0, "name": "cafe", "type": "nwr", "filters": ["cafe"]}]}
    answer, _ = bridge.request("merge", None, current=current, sent=empty, received=received, imr=imr)
    assert answer["ok"] and answer["result"]["areaChanged"] is True
    assert answer["result"]["spotQuery"]["area"] == imr["area"]


def test_call_runs_a_function_of_src_lib(bridge):
    answer, _ = bridge.request("call", module="src/lib/units.ts", fn="parseLength", args=["1,5 km"])
    assert answer["ok"] and answer["result"] == 1500


def test_call_refuses_what_is_not_a_function_of_src_lib(bridge):
    for module, fn in (("src/lib/../../package.json", "x"), ("e2e/node/bridge.mjs", "x"), ("src/lib/units.ts", "nothing")):
        answer, _ = bridge.request("call", module=module, fn=fn, args=[])
        assert not answer["ok"] and answer["error"].startswith("call:"), (module, answer)


def test_summary_and_search_result_ops_for_the_conversation_suite(bridge):
    """The summary box (summaryOf) and what the next chat message carries about the last search."""
    spot_query = {"area": {"type": "area", "value": "Bonn, Germany"}, "edges": [],
                  "nodes": [{"id": 0, "name": "cafe", "display_name": "cafes", "type": "nwr", "filters": []}]}
    chat_query = {"area": {"type": "area", "value": "Bonn"}, "relations": [],
                  "entities": [{"id": 0, "name": "cafe", "type": "nwr", "properties": [{"name": "colour", "value": "red"}]}]}
    answer, _ = bridge.request("summary", None, spotQuery=spot_query, chatQuery=chat_query)
    assert answer["ok"] and answer["result"]["pills"] == ["cafes colour red"] and answer["result"]["place"] == "in Bonn"
    assert answer["result"]["text"] == "Searching for (cafes colour red) in Bonn"
    answer, _ = bridge.request("summary", None, spotQuery={**spot_query, "nodes": []}, chatQuery=None)
    assert answer["result"]["text"] == ""
    answer, _ = bridge.request("searchResult", None, data={"results": {"features": []}, "sets": {"distinct_sets": [], "stats": {}}})
    assert answer["ok"] and answer["result"]["status"] == "empty" and answer["result"]["total"] == 0
    answer, _ = bridge.request("searchError", None, status=413, body={"message": "areaExceedsLimit", "detail": "too big"})
    assert answer["ok"] and answer["result"]["status"] == "refused"
