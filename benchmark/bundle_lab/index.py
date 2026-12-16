"""A local copy of SPOT's tag search, built from any bundle sheet (Elasticsearch + the tag search API).

    python -m bundle_lab.index build data/work/bundles/base.xlsx --name base   # sheet -> local index "base"
    python -m bundle_lab.index serve --name base     # tag search API on http://127.0.0.1:5081/search_osm_tag_v2
    python -m bundle_lab.index serve --name base --search-ops bundle_lab/tagsearch_fusion.py --env FUSION=rrf
    python -m bundle_lab.index status
    python -m bundle_lab.index down                  # stop and remove this lab's containers

Point the chat at the local copy with
`SPOT_TAG_SEARCH_URL=http://127.0.0.1:5081/search_osm_tag_v2` (the live `/api/search` path is a
proxy in front of the same endpoint; `detail` makes no difference there).

Containers: `spot-bundles-es` (Elasticsearch 8.6.2, port 9201) and `spot-bundles-tagsearch`
(port 5081), both on the host network bound to 127.0.0.1 (on this machine the host cannot reach
containers on a Docker bridge network). The tag search image is built from a
clone of the tag search repository's main branch in `data/work/src/tag-search-api` (the code
the live service runs: it returns `cluster_id` and `descriptors`). The embedding model is
`sentence-transformers/all-mpnet-base-v2` from the local Hugging Face cache, as in the live
service. Index rows come from `bundle_lab.sheet` (the logic of tags_to_imr.py); embeddings are
cached in `data/work/bundles/emb/`, so a rebuild after a small change takes seconds.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from .sheet import write_index_file

ROOT = Path(os.environ.get("SPOT_CHATBOT_DIR") or Path(__file__).resolve().parents[2] / "api" / "tools" / "chat")   # the chat scripts (data/work, spot_api.chat)
WORK = ROOT / "data" / "work" / "bundles"
SRC = ROOT / "data" / "work" / "src" / "tag-search-api"
REPO_URL = "https://github.com/dw-innovation/kid2-spot-osm-tag-search-api.git"
ES_NAME, ES_PORT, ES_IMAGE = "spot-bundles-es", 9201, "docker.elastic.co/elasticsearch/elasticsearch:8.6.2"
API_NAME, API_PORT = "spot-bundles-tagsearch", 5081
ES_URL = f"http://127.0.0.1:{ES_PORT}"
API_URL = f"http://127.0.0.1:{API_PORT}/search_osm_tag_v2"
CONFIDENCE = 0.5          # the tag search's SEARCH_CONFIDENCE (its function default); kNN scores are >= 0.5 anyway
MODEL_REPO = "models--sentence-transformers--all-mpnet-base-v2"


def sh(*args: str, check: bool = True, capture: bool = False) -> str:
    result = subprocess.run(args, check=False, text=True, capture_output=capture)
    if check and result.returncode:
        sys.exit(f"Command failed ({result.returncode}): {' '.join(args[:4])} ...\n{(result.stderr or '')[-2000:]}")
    return (result.stdout or "").strip() if capture else ""


def running(name: str) -> bool:
    return sh("docker", "ps", "-q", "--filter", f"name=^{name}$", capture=True) != ""


def model_mount(model_repo: str = MODEL_REPO) -> tuple[str, str]:
    """(docker -v argument, model path inside the container). The whole cache folder of the model
    is mounted, because a snapshot's files are symlinks into its blobs folder."""
    repo = Path.home() / ".cache" / "huggingface" / "hub" / model_repo
    found = sorted((repo / "snapshots").glob("*/modules.json"))
    if not found:
        sys.exit(f"Embedding model not found under {repo}; download it to the Hugging Face cache first.")
    return f"{repo}:/hfmodel:ro", f"/hfmodel/snapshots/{found[-1].parent.name}"


def image() -> str:
    """Tag search image built from the clone's HEAD (cloned on first use)."""
    if not SRC.exists():
        SRC.parent.mkdir(parents=True, exist_ok=True)
        sh("git", "clone", "-q", REPO_URL, str(SRC))
    commit = sh("git", "-C", str(SRC), "rev-parse", "--short", "HEAD", capture=True)
    tag = f"spot-bundles-tagsearch:{commit}"
    if not sh("docker", "images", "-q", tag, capture=True):
        print(f"Building {tag} (a few minutes, once)...")
        sh("docker", "build", "--network", "host", "-q", "-t", tag, str(SRC))
    return tag


def wait_for(url: str, seconds: int = 180) -> None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=5):
                return
        except Exception:
            time.sleep(2)
    sys.exit(f"{url} did not answer within {seconds} s")


def es_up() -> None:
    if not running(ES_NAME):
        sh("docker", "rm", "-f", ES_NAME, check=False, capture=True)
        sh("docker", "run", "-d", "--name", ES_NAME, "--network", "host",
           "-e", f"http.port={ES_PORT}", "-e", f"transport.port={ES_PORT + 100}", "-e", "http.host=127.0.0.1",
           "-e", "transport.host=127.0.0.1", "-e", "xpack.security.enabled=false", "-e", "discovery.type=single-node",
           "-e", "ES_JAVA_OPTS=-Xms2g -Xmx2g", "-e", "cluster.routing.allocation.disk.threshold_enabled=false",
           # one write thread: documents reach the segment (and its HNSW graph) in file order on every build
           "-e", "thread_pool.write.size=1",
           ES_IMAGE, capture=True)
    wait_for(ES_URL)


def _worker(*args: str, mounts: list[tuple[Path, str]] = (), model_repo: str = MODEL_REPO) -> str:
    volumes = [("-v", f"{Path(__file__).parent}:/lab:ro"), ("-v", f"{WORK}:/work"),
               ("-v", model_mount(model_repo)[0]), ("-v", f"{SRC / 'es_configs' / 'manual_mapping'}:/configs:ro")]
    volumes += [("-v", f"{host}:{inside}:ro") for host, inside in mounts]
    command = ["docker", "run", "--rm", "--network", "host", "--user", "1000:1000",
               "-e", f"SEARCH_ENGINE_HOST=http://127.0.0.1:{ES_PORT}", "-e", f"SENT_TRANSFORMER={model_mount(model_repo)[1]}",
               "-e", "HF_HUB_OFFLINE=1", "-e", "TRANSFORMERS_OFFLINE=1", "-e", "HOME=/tmp"]
    for pair in volumes:
        command += list(pair)
    command += ["--entrypoint", "python", image(), "/lab/es_worker.py", *args]
    return sh(*command, capture=True)


def build(sheet: str, name: str) -> dict:
    """Sheet -> index rows -> local Elasticsearch index `name`. Returns the worker's report."""
    es_up()
    index_file = WORK / "index" / f"{name}.jsonl"
    rows = write_index_file(sheet, index_file)
    out = _worker("index", "--file", f"/work/index/{name}.jsonl", "--index", name, "--cache", "/work/emb")
    report = json.loads(out.splitlines()[-1])
    report["rows"] = rows
    settle(name)
    return report


def settle(name: str, seconds: int = 120) -> None:
    """Wait until the index is one searchable segment, so queries right after a build see the merged graph."""
    deadline = time.time() + seconds
    while time.time() < deadline:
        with urllib.request.urlopen(f"{ES_URL}/_cat/segments/{name}?h=segment,searchable&format=json", timeout=10) as r:
            segments = json.load(r)
        if len(segments) == 1 and str(segments[0].get("searchable")) == "true":
            break
        urllib.request.urlopen(urllib.request.Request(f"{ES_URL}/{name}/_refresh", method="POST"), timeout=30).close()
        time.sleep(1)


def embed(texts: list[str], model_repo: str = MODEL_REPO, cache: str = "emb") -> None:
    """Put the vectors of these texts into the cache `data/work/bundles/<cache>/` (for query phrases;
    another model needs its own cache folder)."""
    es_up()
    (WORK / "tmp").mkdir(parents=True, exist_ok=True)
    path = WORK / "tmp" / "embed.txt"
    path.write_text("\n".join(t.replace("\n", " ") for t in texts) + "\n", encoding="utf-8")
    _worker("embed", "--file", "/work/tmp/embed.txt", "--cache", f"/work/{cache}", model_repo=model_repo)


def serve(name: str, search_ops: Path | None = None, env: dict | None = None, model_repo: str = MODEL_REPO) -> None:
    """search_ops: a replacement for the API's `search_engine/search_ops.py` (a local experiment,
    e.g. `bundle_lab/tagsearch_fusion.py`), mounted over the image's file; env: more settings for it."""
    es_up()
    sh("docker", "rm", "-f", API_NAME, check=False, capture=True)
    extra = ["-v", f"{Path(search_ops).resolve()}:/app/search_engine/search_ops.py:ro"] if search_ops else []
    for key, value in (env or {}).items():
        extra += ["-e", f"{key}={value}"]
    sh("docker", "run", "-d", "--name", API_NAME, "--network", "host",
       "-v", model_mount(model_repo)[0], "-e", f"SEARCH_ENGINE_HOST=http://127.0.0.1:{ES_PORT}",
       "-e", f"SENT_TRANSFORMER={model_mount(model_repo)[1]}", "-e", f"SEARCH_CONFIDENCE={CONFIDENCE}", "-e", f"MANUAL_MAPPING={name}",
       "-e", "COLOR_MAPPING=color_mappings", "-e", "HF_HUB_OFFLINE=1", "-e", "TRANSFORMERS_OFFLINE=1", *extra,
       image(), "sh", "-c", f"exec uvicorn main:app --port {API_PORT} --host 127.0.0.1", capture=True)
    wait_for(f"{API_URL}?word=pub&limit=1", seconds=300)
    print(f"Tag search on {API_URL} (index {name})")


def down() -> None:
    for name in (API_NAME, ES_NAME):
        sh("docker", "rm", "-f", name, check=False, capture=True)


def status() -> None:
    print(sh("docker", "ps", "-a", "--filter", "name=^spot-bundles-", "--format", "{{.Names}}\t{{.Status}}\t{{.Ports}}",
             capture=True) or "no lab containers")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="action", required=True)
    b = sub.add_parser("build")
    b.add_argument("sheet")
    b.add_argument("--name", default="base")
    s = sub.add_parser("serve")
    s.add_argument("--name", default="base")
    s.add_argument("--search-ops", help="replacement search_ops.py, e.g. bundle_lab/tagsearch_fusion.py")
    s.add_argument("--env", action="append", default=[], help="KEY=VALUE for the API container (repeatable)")
    sub.add_parser("down")
    sub.add_parser("status")
    args = parser.parse_args()
    if args.action == "build":
        print(json.dumps(build(args.sheet, args.name)))
    elif args.action == "serve":
        serve(args.name, args.search_ops, dict(e.split("=", 1) for e in args.env))
    elif args.action == "down":
        down()
    else:
        status()


if __name__ == "__main__":
    main()
