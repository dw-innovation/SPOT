from loguru import logger


def construct_bm25_query(query):
    """
    Construct a BM25 full-text search query on the 'name' field.

    Args:
        query (str): The input search term.

    Returns:
        dict: A BM25 query compatible with Elasticsearch.
    """
    return {"match": {"name": query}}


def construct_knn_query(query_vector):
    """
    Construct a k-NN (vector similarity) search query.

    Args:
        query_vector (List[float]): The embedding vector for the input query.

    Returns:
        dict: A k-NN query compatible with Elasticsearch's approximate vector search.
    """
    return {
        "field": "embeddings",
        "query_vector": query_vector,
        "k": 10,
        "num_candidates": 100
    }


# The placeholder values of the bundles: "any value", "a value the model fills in", "a number".
PLACEHOLDERS = ("***any***", "***example***", "***numeric***")


def lowercase_placeholders(imr):
    """The bundle's filters with each placeholder value in lower case.

    Eight road bundles write `***ANY***`; the services that read the filters compared the
    placeholder in lower case, so "a road" lost its `area:highway=***ANY***` part. Applied
    to every answer, so an index filled before this change answers the same way.
    """
    if isinstance(imr, list):
        return [lowercase_placeholders(part) for part in imr]
    if isinstance(imr, dict):
        out = {key: lowercase_placeholders(value) for key, value in imr.items()}
        value = out.get("value")
        if isinstance(value, str) and value.strip().lower() in PLACEHOLDERS:
            out["value"] = value.strip().lower()
        return out
    return imr


def search_manual_mapping(word, client, model, index_name, confidence=0.5, limit=1):
    """
    Search for a manual mapping of an OSM tag using both BM25 and k-NN search.

    Args:
        word (str): The search query.
        client (Elasticsearch): Elasticsearch client instance.
        model: The model used to encode the query into a vector.
        index_name (str): Name of the Elasticsearch index.
        confidence (float): Minimum acceptable score for returned results.
        limit (int): Maximum number of results to return.

    Returns:
        List[dict]: A list of matching OSM tag documents, each containing 'imr', 'name', and 'score'.

    Notes:
        Combines semantic vector search and keyword match using hybrid search.
    """
    query_vector = model.encode(word)
    resp = client.search(index=index_name,
                         query=construct_bm25_query(query=word),
                         knn=construct_knn_query(query_vector),
                         source=["imr", "name", "cluster_id", "descriptors"],
                         request_timeout=30)

    num_docs = resp['hits']['total']['value']
    if num_docs == 0:
        print("No document is matched")
        return []

    else:
        results = resp['hits']['hits'][:limit]

        search_results = []

        for result in results:
            if result['_score'] < confidence:
                continue

            search_results.append({
                'imr': result['_source']['imr'],
                'cluster_id': result['_source']['cluster_id'],
                "name": result['_source']['name'],
                "score": result['_score'],
                'descriptors': result['_source']['descriptors']
            })

        return search_results

# ----- Normalised fusion per bundle (BM25 and vector search) ------------------------------ #
#
# The query above adds a raw BM25 score (about 1.5-15) to a kNN score ((1 + cosine) / 2, 0.5-1), so
# one shared word beats a near-perfect meaning ("street light" -> street), and since the kNN
# part never falls below 0.5 a cut at 0.5 keeps every word, invented ones too. The fused
# search below puts both on one 0-1 scale per bundle:
#
#     score = w * (the bundle's best BM25 / the word's best BM25) + (1 - w) * (the bundle's best cosine)
#
# so a threshold can say "no match". The cosines are exact over every descriptor (a script score;
# the index holds about 10,000 vectors), each bundle answers once, and ties go to the higher cosine,
# then the bundle id, never to the order of the file ("power grid" -> cattle grid).

class SearchFailed(RuntimeError):
    """One of the fused search's searches failed in Elasticsearch (a 503, like a failed request)."""


FUSED_SOURCE = ["imr", "name", "cluster_id", "descriptors"]
BM25_SIZE = 200          # BM25 hits per word
NEAREST = 100            # descriptors by cosine per word (more when more results are asked for)


def bm25_query(word, fields=("name",)):
    """A BM25 match on one field, or on several with their scores added."""
    if len(fields) == 1:
        return {"match": {fields[0]: word}}
    return {"bool": {"should": [{"match": {field: word}} for field in fields]}}


def cosine_query(query, vector):
    """Every document `query` matches, scored by its cosine to `vector` (plus 1: scores must be >= 0)."""
    return {"script_score": {"query": query, "script": {
        "source": "cosineSimilarity(params.v, 'embeddings') + 1.0", "params": {"v": vector}}}}


def fuse_per_bundle(bm25_hits, cosine_hits, weight):
    """The fusion of the hits of the searches: [(score, cosine, source of the bundle's best descriptor)], best first.

    bm25_hits: Elasticsearch hits of the BM25 search (their `_score` is BM25); cosine_hits: hits whose
    `_score` is the cosine + 1 (the BM25 hits' own cosines and the nearest descriptors).
    """
    bm25, cosine, source, bundle_of = {}, {}, {}, {}
    for hit in bm25_hits:
        name = hit["_source"]["name"]
        bm25[name] = max(bm25.get(name, 0.0), hit["_score"])
        source.setdefault(name, hit["_source"])
    for hit in cosine_hits:
        name = hit["_source"]["name"]
        # Back to a plain cosine (-1 to 1): cosine_query added 1 to keep scores positive.
        cosine[name] = max(cosine.get(name, -1.0), hit["_score"] - 1.0)
        source.setdefault(name, hit["_source"])
    for name, src in source.items():
        bundle_of[name] = src["cluster_id"]
    # The word's best BM25 score scales all BM25 scores; 0 when nothing matched by BM25.
    top = max(bm25.values(), default=0.0)

    def fused(lexical, meaning):
        return weight * (lexical / top if top > 0 else 0.0) + (1 - weight) * meaning

    best_bm25, best_cos, best_doc = {}, {}, {}
    for name, bundle in bundle_of.items():
        if name in bm25:
            best_bm25[bundle] = max(best_bm25.get(bundle, 0.0), bm25[name])
        if name in cosine:
            best_cos[bundle] = max(best_cos.get(bundle, -1.0), cosine[name])
        # the descriptor a bundle answers with: its best by the same fusion, one descriptor at a time
        doc_score = (fused(bm25.get(name, 0.0), cosine.get(name, -1.0)), name)
        if bundle not in best_doc or doc_score > best_doc[bundle]:
            best_doc[bundle] = doc_score
    ranked = []
    for bundle in best_doc:
        meaning = best_cos.get(bundle, -1.0)
        ranked.append((fused(best_bm25.get(bundle, 0.0), meaning), meaning, bundle))
    ranked.sort(key=lambda item: (-item[0], -item[1], item[2]))
    return [(score, meaning, source[best_doc[bundle][1]]) for score, meaning, bundle in ranked]


def search_fused(word, client, model, index_name, no_match=0.0, limit=1, weight=0.2, fields=("name",)):
    """The best bundles for a word by the normalised fusion; a bundle scoring below `no_match` is no match.

    One msearch: BM25 (top 200), the cosine of the same BM25 hits, and the exact cosine of every
    descriptor (top 100, or 4 per result asked for above 25). Returns the live answer's fields,
    `score` on the fusion's 0-1 scale.
    """
    vector = [float(x) for x in model.encode(word)]
    lexical = bm25_query(word, fields)
    nearest = max(NEAREST, 4 * limit)
    searches = [
        {"index": index_name}, {"query": lexical, "size": BM25_SIZE, "_source": FUSED_SOURCE},
        {"index": index_name}, {"query": cosine_query(lexical, vector), "size": BM25_SIZE, "_source": FUSED_SOURCE},
        {"index": index_name}, {"query": cosine_query({"match_all": {}}, vector), "size": nearest,
                                "_source": FUSED_SOURCE},
    ]
    answers = client.msearch(searches=searches, request_timeout=30)["responses"]
    for answer in answers:
        if "error" in answer:
            raise SearchFailed(f"search failed: {str(answer['error'])[:200]}")
    bm25_hits, own_cosines, nearest_hits = (answer["hits"]["hits"] for answer in answers)
    results = []
    for score, _, src in fuse_per_bundle(bm25_hits, own_cosines + nearest_hits, weight):
        if score < no_match:
            break                        # best first: everything after is below too
        results.append({
            "imr": lowercase_placeholders(src["imr"]),
            "cluster_id": src["cluster_id"],
            "name": src["name"],
            "score": round(score, 4),
            "descriptors": src["descriptors"],
        })
        if len(results) == limit:
            break
    if not results:
        logger.info("search_fused: no bundle reaches {}", no_match)
    return results


# British and other spellings of the colour words the colour sheet writes in US English.
COLOUR_SPELLINGS = {"grey": "gray", "greyish": "grayish", "colour": "color", "aluminium": "aluminum"}


def normalise_colour(word):
    """A colour as the colour index stores its descriptors.

    The index keeps each descriptor as one exact keyword in lower case ("light gray"), so
    "Red", " dark  grey " or "Dark-Grey" missed. Lower case, hyphens and underscores as
    spaces, single spaces, and "grey" as "gray".
    """
    text = str(word or "").lower().replace("-", " ").replace("_", " ")
    return " ".join(COLOUR_SPELLINGS.get(part, part) for part in text.split())


def colour_candidates(word):
    """The normalised colour, then its last word ("dark blue" → "blue"), without repeats."""
    colour = normalise_colour(word)
    candidates = [colour] if colour else []
    parts = colour.split()
    if len(parts) > 1:
        candidates.append(parts[-1])
    return candidates


def search_color_mapping(word, client, index_name, limit=1):
    """
    Search for color descriptor mappings in the color index using BM25.

    The colour is normalised first (`normalise_colour`); a colour of several words that the
    index does not know is tried by its last word ("dark blue" finds "blue").

    Args:
        word (str): The input color descriptor to search for.
        client (Elasticsearch): Elasticsearch client instance.
        index_name (str): Name of the color mapping index.
        limit (int): Number of results to return (default is 1).

    Returns:
        dict or None: A dictionary with the matched 'name' and its corresponding 'color_values',
                      or None if no match is found (the HTTP answer is then null; callers use
                      the colour as written).
    """
    for candidate in colour_candidates(word):
        resp = client.search(index=index_name,
                             query=construct_bm25_query(query=candidate),
                             source=["name", "color_values"],
                             request_timeout=30)

        if resp['hits']['total']['value'] == 0 or not resp['hits']['hits']:
            continue
        result = resp['hits']['hits'][:limit][0]
        return {
            "name":  result['_source']['name'],
            "color_values": result['_source']["color_values"],
        }
    logger.info("search_color_mapping: no colour matched")
    return None
