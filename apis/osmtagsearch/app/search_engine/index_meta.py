"""Which model made an index's vectors, kept in the index mapping's `_meta` by `index.py`.

`model` and `probe`: the model setting and the first numbers of the probe text's vector. A service
whose model gives another vector (another `SENT_TRANSFORMER`, e.g. the multilingual one) would
compare its words with vectors of another space and answer nonsense without an error; `/health`
says so (503) until the index is filled again with that model. An index without `_meta` (filled
before this change) passes with a note.
"""

from __future__ import annotations

import time

PROBE = "bus stop"
PROBE_DIMS = 16
# Largest difference allowed per number between the stored and the live probe vector.
PROBE_TOLERANCE = 1e-3
CACHE_SECONDS = 30

# alias -> (time it was read, its _meta), so /health does not ask Elasticsearch on every call.
_cache: dict = {}


def probe_vector(model) -> list[float]:
    return [round(float(x), 6) for x in list(model.encode(PROBE))[:PROBE_DIMS]]


def meta_for(model, model_setting: str) -> dict:
    """The `_meta` an index filled with this model carries."""
    return {"model": model_setting, "probe": probe_vector(model)}


def read_meta(client, alias: str, now: float | None = None) -> dict:
    """The `_meta` of the index behind `alias` ({} when it has none), remembered 30 s."""
    now = time.monotonic() if now is None else now
    hit = _cache.get(alias)
    if hit and now - hit[0] < CACHE_SECONDS:
        return hit[1]
    answer = dict(client.indices.get_mapping(index=alias))
    meta = next(iter(answer.values()), {}).get("mappings", {}).get("_meta", {}) if answer else {}
    _cache[alias] = (now, meta)
    return meta


def model_problem(meta: dict, model) -> str | None:
    """Why the index's vectors do not fit the running model, or None."""
    probe = meta.get("probe")
    if not probe:
        return None
    mine = probe_vector(model)
    if len(mine) != len(probe) or max(abs(a - b) for a, b in zip(mine, probe)) > PROBE_TOLERANCE:
        return (f"the index was filled with the model {meta.get('model')!r}, which embeds words differently from "
                "the running SENT_TRANSFORMER: fill the index again with the running model (README, TS2)")
    return None
