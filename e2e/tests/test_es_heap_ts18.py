"""TS18: Elasticsearch gets at most 1 GB of heap by default and keeps its disk watermarks.

The tag search's two indexes hold about 9,000 documents (under 30 MB of vectors); the umbrella
compose gave 8 GB. The local stack measured 0.36 GB used of 1 GB after a full reindex.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def heap(text):
    [opts] = re.findall(r"ES_JAVA_OPTS=(.*)", text)
    sizes = re.findall(r"-Xm[sx]\$\{SPOT_ES_HEAP:-(\w+)\}|-Xm[sx](\w+)", opts)
    return {a or b for a, b in sizes}


def test_the_umbrella_compose_gives_one_gigabyte_unless_told_otherwise():
    text = (ROOT / "docker-compose.yml").read_text()
    assert heap(text) == {"1g"}
    assert "${SPOT_ES_HEAP:-1g}" in text
    assert "threshold_enabled=false" not in text


def test_the_local_stack_runs_with_the_same_heap_and_its_watermarks():
    text = (ROOT / "e2e" / "compose.lodestar.yml").read_text()
    assert heap(text) == {"1g"}
    assert "threshold_enabled=false" not in text
