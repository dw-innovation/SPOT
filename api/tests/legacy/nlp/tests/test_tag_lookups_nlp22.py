"""The tag lookups share one HTTP client, run at the same time, and check TLS.

Each lookup opened a new client (a new connection and TLS handshake), the lookups of a request
ran one after another, and certificates were not checked. No service here: httpx's own mock
transport answers, and an invented search that waits counts how many lookups run at once.
"""

import asyncio
import copy

import httpx
import pytest

import app.adopt_generation as adopt

INDEX = {
    "cafe": [{"or": [{"key": "amenity", "operator": "=", "value": "cafe"}]}],
    "bench": [{"or": [{"key": "amenity", "operator": "=", "value": "bench"}]}],
    "pharmacy": [{"or": [{"key": "amenity", "operator": "=", "value": "pharmacy"}]}],
    "cuisine": [{"or": [{"key": "cuisine", "operator": "=", "value": "***example***"}]}],
    "name": [{"or": [{"key": "name", "operator": "~", "value": "***example***"}]}],
}


def test_lookups_share_one_client_that_checks_tls(monkeypatch):
    made = []

    def answer(request):
        return httpx.Response(200, json=[{"imr": INDEX[request.url.params["word"]]}])

    def new_client():
        made.append(httpx.AsyncClient(transport=httpx.MockTransport(answer)))
        return made[-1]

    monkeypatch.setattr(adopt, "new_client", new_client)
    monkeypatch.setattr(adopt, "SEARCH_ENDPOINT", "http://tags.invalid/search_osm_tag_v2")

    async def three_lookups():
        results = [await adopt.search_osm_tag(word) for word in ("cafe", "bench", "pharmacy")]
        await adopt.close_tag_search_client()
        return results

    results = asyncio.run(three_lookups())
    assert [r[0]["imr"] for r in results] == [INDEX["cafe"], INDEX["bench"], INDEX["pharmacy"]]
    assert len(made) == 1 and made[0].is_closed
    assert adopt.TAG_SEARCH_VERIFY_TLS is True


def test_the_default_client_verifies_certificates(monkeypatch):
    seen = {}
    original = httpx.AsyncClient

    def spy(**kwargs):
        seen.update(kwargs)
        return original(**kwargs)

    monkeypatch.setattr(adopt.httpx, "AsyncClient", spy)
    client = adopt.new_client()
    asyncio.run(client.aclose())
    assert seen == {"verify": True, "timeout": adopt.TAG_SEARCH_TIMEOUT_SECONDS}  # a lookup has a deadline (23)


class SlowSearch:
    """An invented tag search that takes 50 ms per lookup and records how many run at once."""

    def __init__(self):
        self.running = self.most = 0
        self.asked = []

    async def __call__(self, word):
        self.asked.append(word)
        self.running += 1
        self.most = max(self.most, self.running)
        await asyncio.sleep(0.05)
        self.running -= 1
        return [{"imr": copy.deepcopy(INDEX[word])}] if word in INDEX else []


PARSED = {
    "area": {"type": "area", "value": "Bonn"},
    "entities": [
        {"id": 0, "name": "cafe", "type": "nwr", "properties": [{"name": "cuisine", "value": "thai"}]},
        {"id": 1, "name": "unknown thing", "type": "nwr"},
        {"id": 2, "name": "pharmacy", "type": "nwr", "properties": [{"name": "name", "value": "Adler"},
                                                                    {"name": "no such property"}]},
        {"id": 3, "name": "bench", "type": "nwr"},
    ],
    "relations": [{"type": "dist", "source": 0, "target": 3, "value": "100 m"}],
}


def test_the_lookups_of_a_request_run_at_the_same_time(monkeypatch):
    search = SlowSearch()
    monkeypatch.setattr(adopt, "search_osm_tag", search)
    result = asyncio.run(adopt.adopt_generation(copy.deepcopy(PARSED)))
    assert search.most == len(search.asked) == 7  # 4 objects and 3 properties, all at once
    nodes = result["imr"]["nodes"]
    assert [node["name"] for node in nodes] == ["cafe", "pharmacy", "bench"]
    assert nodes[0]["filters"] == [{"and": [{"or": [{"key": "amenity", "operator": "=", "value": "cafe"}]},
                                            {"key": "cuisine", "operator": "=", "value": "thai"}]}]
    assert [w["type"] for w in result["warnings"]] == ["objectDropped", "propertyDropped"]
    assert result["warnings"][1]["message"]  # the property of the pharmacy, in the objects' order


def test_a_failed_lookup_fails_the_request_after_the_others_finished(monkeypatch):
    finished = []

    async def search(word):
        await asyncio.sleep(0.01 if word == "cafe" else 0.03)
        if word == "cafe":
            raise httpx.ConnectError("tag search down")
        finished.append(word)
        return [{"imr": copy.deepcopy(INDEX.get(word, INDEX["bench"]))}]

    monkeypatch.setattr(adopt, "search_osm_tag", search)
    with pytest.raises(httpx.ConnectError):
        asyncio.run(adopt.adopt_generation(copy.deepcopy(PARSED)))
    assert sorted(finished) == sorted(["unknown thing", "pharmacy", "bench", "cuisine", "name", "no such property"])
