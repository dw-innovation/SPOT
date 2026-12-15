import os
import sys
import time
from datetime import datetime
from typing import Any, Dict, List

from elasticsearch import ApiError, TransportError
from fastapi import FastAPI, Query, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from loguru import logger

# The log keeps no text users typed and no secrets (a product decision): the default
# sink is INFO and up (the searched word is a DEBUG line), and a traceback never prints the values
# of variables (loguru's `diagnose` would print, for example, the service token's secret).
# LOG_LEVEL=DEBUG brings the words back for local debugging.
def configure_log(sink=sys.stderr) -> int:
    logger.remove()
    return logger.add(sink, level=os.getenv("LOG_LEVEL", "INFO").strip().upper() or "INFO", diagnose=False)


configure_log()

import service_auth
from search_engine import bundle_sheet
from search_engine import index_meta
from search_engine.search_ops import search_color_mapping, search_fused, SearchFailed
from search_engine.utils import search_engine_client, load_model, SETTINGS, MANUAL_MAPPING, COLOR_MAPPING

# Initialize FastAPI app
app = FastAPI()

# Allow all origins for CORS
origins = ["*"]

# Add CORS middleware to allow cross-origin requests
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"]
)

# The sentence transformer and the Elasticsearch client, set at start (`load_dependencies`), so
# importing this module (the tests) loads no model.
MODEL = None
SEARCH_ENGINE = None

def find_bundles(word: str, limit: int):
    """The best bundles for a word, by the normalised fusion of BM25 and the vector search."""
    return search_fused(word=word, model=MODEL, client=SEARCH_ENGINE, limit=limit,
                        index_name=MANUAL_MAPPING, no_match=SETTINGS.search_no_match,
                        weight=SETTINGS.search_fusion_weight)


# Input limits of /search_osm_tag_v2. Callers ask for 1 (NLP, frontend) or 5 (chat).
MAX_LIMIT = 50
MAX_WORD_LENGTH = 200


@app.on_event("startup")
def load_dependencies() -> None:
    global MODEL, SEARCH_ENGINE
    problem = service_auth.startup_problem()
    if problem:
        raise RuntimeError(problem)
    MODEL = load_model()
    SEARCH_ENGINE = search_engine_client()


def error_response(status_code: int, error_type: str, message: str) -> JSONResponse:
    """An error as the other SPOT services answer it: status, errorType, and a message that
    starts with the errorType."""
    return JSONResponse(status_code=status_code, content={
        "status": "error", "errorType": error_type, "message": f"{error_type}: {message}"})


# Routes that need no token: the health check (an uptime checker has no credentials; it exposes no data).
OPEN_PATHS = ("/health",)


@app.middleware("http")
async def require_service_token(request: Request, call_next):
    """Every route but /health needs the service token; a monitor token is read-only
    and every route here only reads."""
    if request.method != "OPTIONS" and request.url.path not in OPEN_PATHS:
        try:
            claims = service_auth.authorize(request.headers)
        except service_auth.ServiceTokenError as exc:
            return error_response(status.HTTP_401_UNAUTHORIZED, "unauthenticated", str(exc))
        request.state.caller = claims["sub"]
    return await call_next(request)


@app.exception_handler(RequestValidationError)
def invalid_input(request: Request, exc: RequestValidationError) -> JSONResponse:
    problems = "; ".join(
        f"{'.'.join(str(part) for part in error['loc'][1:]) or 'request'}: {error['msg']}"
        for error in exc.errors())
    return error_response(status.HTTP_422_UNPROCESSABLE_ENTITY, "invalidInput", problems)


@app.exception_handler(ApiError)
@app.exception_handler(TransportError)
@app.exception_handler(SearchFailed)
def search_unavailable(request: Request, exc: Exception) -> JSONResponse:
    logger.error(f"{request.url.path}: Elasticsearch failed: {type(exc).__name__}: {exc}")
    return error_response(status.HTTP_503_SERVICE_UNAVAILABLE, "searchUnavailable",
                          f"the search index did not answer ({type(exc).__name__})")


@app.exception_handler(Exception)
def internal_error(request: Request, exc: Exception) -> JSONResponse:
    logger.opt(exception=exc).error(f"{request.url.path}: unexpected error")
    return error_response(status.HTTP_500_INTERNAL_SERVER_ERROR, "internalError",
                          f"{type(exc).__name__} (see the service log)")

# Per-check deadline for /health. A health check that can hang is worse than
# none, so this stays well below any uptime checker's own timeout.
HEALTH_TIMEOUT = SETTINGS.health_timeout

def _run_check(name: str, check):
    """Run one dependency check, recording latency and never raising."""
    started = time.monotonic()
    try:
        detail = check()
        ok = True
    except Exception as exc:
        ok = False
        detail = f"{type(exc).__name__}: {exc}"
    return {
        "ok": ok,
        "latencyMs": int((time.monotonic() - started) * 1000),
        "detail": detail,
        "critical": True,
    }


def _check_elasticsearch() -> str:
    """
    Confirm Elasticsearch answers and still holds the mapping index.

    The timeout goes through .options(): in elasticsearch-py 8 the generated
    API methods do not take request_timeout as a keyword argument.
    """
    client = SEARCH_ENGINE.options(request_timeout=HEALTH_TIMEOUT)
    if not client.ping():
        raise RuntimeError("ping failed")
    if not client.indices.exists(index=MANUAL_MAPPING):
        raise RuntimeError(f"index '{MANUAL_MAPPING}' is missing")
    return f"reachable, index '{MANUAL_MAPPING}' present"


def _check_model() -> str:
    """The sentence transformer is loaded at start and embeds words as the index's vectors were made."""
    if MODEL is None:
        raise RuntimeError("sentence transformer not loaded")
    meta = index_meta.read_meta(SEARCH_ENGINE.options(request_timeout=HEALTH_TIMEOUT), MANUAL_MAPPING)
    problem = index_meta.model_problem(meta, MODEL)
    if problem:
        raise RuntimeError(problem)
    return "sentence transformer loaded" + ("" if meta.get("probe") else " (the index records no model)")


@app.get("/health")
def health() -> JSONResponse:
    """
    Report whether this service can actually answer a tag lookup.

    Returns 200 while every dependency answers and 503 otherwise, so an uptime
    check needs no body parsing, while the body names each dependency with its
    latency so an alert can say what broke.

    Elasticsearch going away is exactly how this service failed before, and it
    showed up only as 500s on the search endpoints.
    """
    started = time.monotonic()
    checks: Dict[str, Any] = {
        "elasticsearch": _run_check("elasticsearch", _check_elasticsearch),
        "model": _run_check("model", _check_model),
    }
    healthy = all(c["ok"] for c in checks.values())

    return JSONResponse(
        content={
            "status": "ok" if healthy else "degraded",
            "timestamp": f"{datetime.now():%Y-%m-%dT%H:%M:%S%z}",
            "durationMs": int((time.monotonic() - started) * 1000),
            "checks": checks,
        },
        status_code=status.HTTP_200_OK
        if healthy
        else status.HTTP_503_SERVICE_UNAVAILABLE,
    )


@app.get("/search_osm_tag_v2")
def func_search_in_manual_mapping(
        word: str = Query(..., max_length=MAX_WORD_LENGTH),
        limit: int = Query(1, ge=1, le=MAX_LIMIT)):
    """
    Search for OSM (OpenStreetMap) tags using a manually defined mapping index.

    Args:
        word (str): The search keyword to look up in the manual mapping (at most 200 characters;
            empty or blank is no match: `[]`).
        limit (int): Maximum number of results to return, 1 to 50 (default 1).

    Returns:
        List[Dict]: A list of matched results with scores and tags.

    Description:
        This endpoint uses a custom search engine and preloaded model to perform
        a semantic search over a manually curated OSM tag index. The results are
        filtered by confidence threshold and limited by the `limit` parameter.
        Input that does not fit is a 422 `invalidInput`; Elasticsearch failing is a 503
        `searchUnavailable`. The log has the hits' names and scores; the word itself
        only at DEBUG level, since it is part of what a user typed.
    """
    started = time.monotonic()
    word = " ".join(word.split())
    if not word:
        logger.info("search_osm_tag_v2: empty word, no match")
        return []
    results = find_bundles(word, limit)
    logger.debug(f"search_osm_tag_v2 word={word!r}")
    logger.info("search_osm_tag_v2 limit={} hits={} top={} ms={}".format(
        limit, len(results),
        [(hit["name"], round(hit["score"], 3)) for hit in results[:3]],
        int((time.monotonic() - started) * 1000)))
    return results


# The tag list (a product decision): `GET /bundles` serves the one list, `datasets/SPOT_OSM-tag-bundles.csv`, as
# the image holds it (`BUNDLE_LIST`, default the repository's file). Read-only, behind the service token
# like every route but /health; read again when the file changes.
_BUNDLE_LIST: dict = {"stamp": None, "list": None, "by_id": None}


def bundle_list_path() -> str:
    return os.getenv("BUNDLE_LIST") or str(bundle_sheet.SHEET)


def current_bundle_list() -> dict:
    path = bundle_list_path()
    stat = os.stat(path)
    stamp = (path, stat.st_mtime_ns, stat.st_size)
    if _BUNDLE_LIST["stamp"] != stamp:
        listed = bundle_sheet.bundle_list(path)
        _BUNDLE_LIST.update(stamp=stamp, list=listed, by_id={b["id"]: b for b in listed["bundles"]})
    return _BUNDLE_LIST


def _bundle_list_or_error():
    try:
        return current_bundle_list(), None
    except (OSError, ValueError) as exc:
        logger.error(f"/bundles: the tag list cannot be served: {exc}")
        return None, error_response(status.HTTP_503_SERVICE_UNAVAILABLE, "bundleListUnavailable",
                                    f"the tag list cannot be read ({type(exc).__name__}); see the service log")


@app.get("/bundles")
def bundles(request: Request):
    """The whole tag list: `version` (the first 16 hex digits of the list file's sha256), `count`
    and `bundles`, each with `id`, `name` (its first descriptor), `descriptors`, `tags` (as the
    list writes them), `imr` (the filters the search returns), `area_point`, `core_prop` and `row`
    (its line in the list). The version is also the ETag: a request with `If-None-Match` and the
    same version gets a 304 without a body."""
    cached, problem = _bundle_list_or_error()
    if problem:
        return problem
    listed = cached["list"]
    etag = f'"{listed["version"]}"'
    headers = {"ETag": etag, "Cache-Control": "no-cache"}
    if etag in [tag.strip() for tag in request.headers.get("if-none-match", "").split(",")]:
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    return JSONResponse(content=listed, headers=headers)


@app.get("/bundles/{bundle_id}")
def bundle(bundle_id: str):
    """One bundle of the list by its id (as in `/bundles`, with the list's `version`); 404
    `bundleNotFound` for an id the list does not have."""
    cached, problem = _bundle_list_or_error()
    if problem:
        return problem
    found = cached["by_id"].get(bundle_id.strip().lower())
    if found is None:
        return error_response(status.HTTP_404_NOT_FOUND, "bundleNotFound", "no bundle with this id in the tag list")
    return JSONResponse(content={**found, "version": cached["list"]["version"]},
                        headers={"ETag": f'"{cached["list"]["version"]}"', "Cache-Control": "no-cache"})


@app.get("/color_mapping")
def func_color_mapping(color: str = Query(..., max_length=MAX_WORD_LENGTH)):
    """
    Search for a tag mapping related to a given color.

    Args:
        color (str): The color to search for in the color mapping index.

    Returns:
        Dict or List[Dict]: The most relevant result associated with the given color.

    Description:
        This endpoint queries the color mapping index to find semantic matches
        for the provided color string. It returns the top result (limit = 1).
    """
    return search_color_mapping(word=color,
                                client=SEARCH_ENGINE,
                                index_name=COLOR_MAPPING,
                                limit=1)