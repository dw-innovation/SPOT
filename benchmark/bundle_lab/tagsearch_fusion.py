"""A drop-in `search_engine/search_ops.py` for the tag search API with a choice of score fusion.

Local experiment of the search proposals (session 8), not used by the chat. The lab mounts it over
the API image's file:

    python -m bundle_lab.index serve --name s8_keep --search-ops bundle_lab/tagsearch_fusion.py \\
        --env FUSION=norm --env FUSION_WEIGHT=0.3

Settings (environment): `FUSION` = `sum` (the live behaviour: one request, Elasticsearch adds the
raw BM25 score to the kNN score), `norm` (w * BM25 / the best BM25 of the query + (1 - w) * cosine)
or `rrf` (1 / (c + rank) summed over the BM25 and the kNN list); `FUSION_WEIGHT` (w, default 0.3),
`FUSION_RRF_K` (c, default 60), `FUSION_KNN_K` (nearest descriptors, default 100), `FUSION_BM25_SIZE`
(default 200), `FUSION_UNIT` = `desc` (fuse per descriptor document, as live) or `bundle` (per
bundle: its best BM25 and its best cosine over its descriptors, one hit per bundle, the hit's name
the bundle's best-scoring descriptor). For `norm` and `rrf` one `msearch` sends three searches:
BM25, the cosine of the same BM25 hits (`script_score`) and kNN. The return format is the live one.
"""

import os

FUSION = os.getenv("FUSION", "sum")
WEIGHT = float(os.getenv("FUSION_WEIGHT", "0.3"))
RRF_K = int(os.getenv("FUSION_RRF_K", "60"))
KNN_K = int(os.getenv("FUSION_KNN_K", "100"))
BM25_SIZE = int(os.getenv("FUSION_BM25_SIZE", "200"))
UNIT = os.getenv("FUSION_UNIT", "desc")
SOURCE = ["imr", "name", "cluster_id", "descriptors"]


def construct_bm25_query(query):
    return {"match": {"name": query}}


def construct_knn_query(query_vector, k=10, num_candidates=100):
    return {"field": "embeddings", "query_vector": query_vector, "k": k, "num_candidates": num_candidates}


def fuse_hits(bm25_hits, cos_hits, knn_hits, fusion=FUSION, weight=WEIGHT, rrf_k=RRF_K, unit=UNIT):
    """Hits of the three searches -> [(score, source)] best first.
    bm25_hits: BM25 scores; cos_hits: cosine (-1..1) of the same documents; knn_hits: Elasticsearch
    kNN scores ((1 + cosine) / 2), best first. A document is keyed by its name (descriptors are unique);
    with unit "bundle" by its cluster_id."""
    if unit == "bundle":
        return fuse_bundles(bm25_hits, cos_hits, knn_hits, fusion, weight, rrf_k)
    source, bm25, cos, knn_order = {}, {}, {}, []
    for h in bm25_hits:
        source[h["_source"]["name"]] = h["_source"]
        bm25[h["_source"]["name"]] = h["_score"]
    for h in cos_hits:
        cos[h["_source"]["name"]] = h["_score"] - 1.0          # the script adds 1 (scores must be >= 0)
    for h in knn_hits:
        name = h["_source"]["name"]
        source.setdefault(name, h["_source"])
        cos.setdefault(name, 2 * h["_score"] - 1)
        knn_order.append(name)
    scores = {}
    if fusion == "rrf":
        for r, name in enumerate(sorted(bm25, key=lambda n: -bm25[n]), 1):
            scores[name] = scores.get(name, 0.0) + 1 / (rrf_k + r)
        for r, name in enumerate(knn_order, 1):
            scores[name] = scores.get(name, 0.0) + 1 / (rrf_k + r)
    elif fusion == "norm":
        top = max(bm25.values()) if bm25 else 0.0
        for name in set(bm25) | set(knn_order):
            scores[name] = weight * (bm25.get(name, 0.0) / top if top else 0.0) + (1 - weight) * cos.get(name, -1.0)
    else:
        raise ValueError(f"unknown FUSION {fusion!r}")
    order = sorted(scores, key=lambda n: (-scores[n], n))
    return [(scores[n], source[n]) for n in order]


def fuse_bundles(bm25_hits, cos_hits, knn_hits, fusion, weight, rrf_k):
    """Per bundle: the best BM25 and the best cosine of its descriptors, then the same fusion."""
    cluster = {}
    for h in bm25_hits + knn_hits:
        cluster[h["_source"]["name"]] = h["_source"]["cluster_id"]
    doc_bm25 = {h["_source"]["name"]: h["_score"] for h in bm25_hits}
    doc_cos = {h["_source"]["name"]: h["_score"] - 1.0 for h in cos_hits}
    for h in knn_hits:
        doc_cos.setdefault(h["_source"]["name"], 2 * h["_score"] - 1)
    by_name = {h["_source"]["name"]: h["_source"] for h in bm25_hits + knn_hits}
    bm25, cos, best_doc = {}, {}, {}
    for name, c in cluster.items():
        if name in doc_bm25:
            bm25[c] = max(bm25.get(c, 0.0), doc_bm25[name])
        if name in doc_cos:
            cos[c] = max(cos.get(c, -1.0), doc_cos[name])
    # the descriptor shown for a bundle: its best by the same fusion at descriptor level
    top = max(bm25.values()) if bm25 else 0.0
    for name, c in cluster.items():
        s = weight * (doc_bm25.get(name, 0.0) / top if top else 0.0) + (1 - weight) * doc_cos.get(name, -1.0)
        if c not in best_doc or s > best_doc[c][0]:
            best_doc[c] = (s, name)
    knn_order = sorted(cos, key=lambda c: -cos[c])
    scores = {}
    if fusion == "rrf":
        for r, c in enumerate(sorted(bm25, key=lambda c: -bm25[c]), 1):
            scores[c] = scores.get(c, 0.0) + 1 / (rrf_k + r)
        for r, c in enumerate(knn_order, 1):
            scores[c] = scores.get(c, 0.0) + 1 / (rrf_k + r)
    elif fusion == "norm":
        for c in set(bm25) | set(cos):
            scores[c] = weight * (bm25.get(c, 0.0) / top if top else 0.0) + (1 - weight) * cos.get(c, -1.0)
    else:
        raise ValueError(f"unknown FUSION {fusion!r}")
    order = sorted(scores, key=lambda c: (-scores[c], c))
    return [(scores[c], by_name[best_doc[c][1]]) for c in order]


def search_manual_mapping(word, client, model, index_name, confidence=0.5, limit=1):
    query_vector = model.encode(word)
    if FUSION == "sum":            # the live code path
        resp = client.search(index=index_name, query=construct_bm25_query(query=word),
                             knn=construct_knn_query(query_vector), source=SOURCE, request_timeout=30)
        ranked = [(h["_score"], h["_source"]) for h in resp["hits"]["hits"]]
    else:
        vector = [float(x) for x in query_vector]
        searches = [
            {"index": index_name}, {"query": construct_bm25_query(word), "size": BM25_SIZE, "_source": SOURCE},
            {"index": index_name}, {"query": {"script_score": {
                "query": construct_bm25_query(word),
                "script": {"source": "cosineSimilarity(params.v, 'embeddings') + 1.0", "params": {"v": vector}}}},
                "size": BM25_SIZE, "_source": ["name"]},
            {"index": index_name}, {"knn": construct_knn_query(vector, KNN_K, max(KNN_K, 100) * 2),
                                    "size": KNN_K, "_source": SOURCE},
        ]
        bm25, cos, knn = (r["hits"]["hits"] for r in client.msearch(searches=searches, request_timeout=30)["responses"])
        ranked = fuse_hits(bm25, cos, knn)
        confidence = float("-inf")         # the live cut is on summed scores; these are on another scale
    results = []
    for score, src in ranked[:limit]:
        if score < confidence:
            continue
        results.append({"imr": src["imr"], "cluster_id": src["cluster_id"], "name": src["name"],
                        "score": score, "descriptors": src["descriptors"]})
    return results


def search_color_mapping(word, client, index_name, limit=1):
    """Unchanged from the live code."""
    resp = client.search(index=index_name, query=construct_bm25_query(query=word),
                         source=["name", "color_values"], request_timeout=30)
    if resp["hits"]["total"]["value"] == 0:
        print("No document is matched")
        return None
    result = resp["hits"]["hits"][:limit][0]
    return {"name": result["_source"]["name"], "color_values": result["_source"]["color_values"]}
