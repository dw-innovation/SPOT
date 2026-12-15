"""Reads given objects back out of the pinned .osm.pbf extracts (layer 1, `spotbench.cases.data`).

Run by the bench with pyosmium in its own environment (`uv run --with osmium==4.3.2`), never
imported by it. Reads a JSON object on stdin, {"files": [...], "ids": {"node": [...], "way": [...],
"relation": [...]}}, and prints one JSON object: {"node/1": {"tags": {...}, "lon": .., "lat": ..},
"way/2": {"tags": {...}, "refs": n, "closed": true}, "relation/3": {"tags": {...}, "members": n}};
an id found in no file is missing from the answer.
"""

import json
import sys

import osmium


def main() -> int:
    request = json.load(sys.stdin)
    wanted = {kind: {int(i) for i in ids} for kind, ids in request["ids"].items()}
    every = set().union(*wanted.values()) if wanted else set()
    found = {}
    for path in request["files"]:
        for obj in osmium.FileProcessor(path).with_filter(osmium.filter.IdFilter(every)):
            kind = obj.type_str()
            kind = {"n": "node", "w": "way", "r": "relation"}[kind]
            if obj.id not in wanted.get(kind, ()):
                continue
            entry = {"tags": {tag.k: tag.v for tag in obj.tags}}
            if kind == "node":
                entry["lon"], entry["lat"] = obj.location.lon, obj.location.lat
            elif kind == "way":
                refs = [n.ref for n in obj.nodes]
                entry["refs"], entry["closed"] = len(refs), len(refs) > 2 and refs[0] == refs[-1]
            else:
                entry["members"] = len(obj.members)
            found[f"{kind}/{obj.id}"] = entry
    json.dump(found, sys.stdout, ensure_ascii=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
