"""The chat's view of SPOT's tag search: a Python call into `spot_api.tagsearch`, not a request to another service.

    matches = get_tag_search().search("boozer")      # best first, one per bundle; None if the search is down

It is used to tell the model how SPOT will read an entity name that is not an exact descriptor. The old client asked
`GET <SPOT_TAG_SEARCH_URL>?word=&limit=5`; the answers it read (`name`, `descriptors`, `cluster_id`, `score`) are the
ones `spot_api.tagsearch.search` gives, so `parse_results` is unchanged. A failure (the search index or the model not
there, or a call that takes longer than the limit) is not an error of the chat: the local descriptor check is used for
two minutes, as before.

Settings:  SPOT_TAG_SEARCH_URL      only the empty string means something now: it switches the tag search off (the tests
                                    and a chat without the index do that). Any other value, including an address, is
                                    ignored: the search is in the process;
           SPOT_TAG_SEARCH_TIMEOUT  seconds a call may take once the model is loaded, default 4. The first call loads
                                    the sentence transformer, so it may take SPOT_TAG_SEARCH_COLD_TIMEOUT (default 60).
"""

from __future__ import annotations

import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from functools import lru_cache


@dataclass(frozen=True)
class Match:
    name: str                      # the descriptor that matched
    descriptors: tuple[str, ...]   # all descriptors of that bundle
    bundle_id: str
    score: float


def _in_process_search(word: str, limit: int) -> list[dict]:
    from .. import tagsearch
    return tagsearch.search(word, limit)


class TagSearch:
    RETRY_AFTER = 120  # seconds to wait before trying the search again after a failure
    url = "in-process"   # what /health shows (the debug body) where the old client showed its address

    def __init__(self, timeout: float = 4.0, limit: int = 5, cold_timeout: float = 60.0, call=None):
        self.timeout, self.limit, self.cold_timeout = timeout, limit, cold_timeout
        self._call = call or _in_process_search
        self._cache: dict[str, tuple[Match, ...]] = {}
        self._down_until = 0.0
        self._warm = False
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="chat-tags")
        self._lock = threading.Lock()

    def search(self, word: str) -> tuple[Match, ...] | None:
        """Matches, best first (one per bundle), or None if the search is unavailable."""
        key = " ".join(word.lower().split())
        if key in self._cache:
            return self._cache[key]
        if time.time() < self._down_until:
            return None
        limit = self.timeout if self._warm else max(self.timeout, self.cold_timeout)
        try:
            matches = parse_results(self._pool.submit(self._call, key, self.limit).result(timeout=limit))
            self._warm = True
        except FutureTimeout:
            print(f"Tag search unavailable (no answer in {limit:g} s); using the local descriptor check.")
            self._down_until = time.time() + self.RETRY_AFTER
            return None
        except Exception as exc:  # the index down, the model missing: use the local check for now
            print(f"Tag search unavailable ({exc!r}); using the local descriptor check.")
            self._down_until = time.time() + self.RETRY_AFTER
            return None
        if len(self._cache) < 10_000:
            self._cache[key] = matches
        return matches


def parse_results(results) -> tuple[Match, ...]:
    matches, seen = [], set()
    for item in results or []:
        bundle = item.get("cluster_id") or item.get("name")
        if bundle in seen:
            continue
        seen.add(bundle)
        matches.append(Match(
            name=str(item.get("name", "")),
            descriptors=tuple(str(d) for d in item.get("descriptors") or []),
            bundle_id=str(bundle),
            score=float(item.get("score") or 0.0),
        ))
    return tuple(matches)


@lru_cache(maxsize=1)
def get_tag_search() -> TagSearch | None:
    if os.getenv("SPOT_TAG_SEARCH_URL") is not None and not os.getenv("SPOT_TAG_SEARCH_URL", "").strip():
        return None
    return TagSearch(timeout=float(os.getenv("SPOT_TAG_SEARCH_TIMEOUT", "4")),
                     cold_timeout=float(os.getenv("SPOT_TAG_SEARCH_COLD_TIMEOUT", "60")))
