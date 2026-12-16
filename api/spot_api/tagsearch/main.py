"""The tag search as a module of the API: `GET /search_osm_tag_v2`, `/bundles`, `/bundles/{id}` and `/color_mapping`.

The paths, the parameters, the answers and the error bodies are the old service's (`app/main.py` of the tag search service);
what changed is where they live. The service token is the API's one middleware, `/health` is the API's (this module
adds the checks `elasticsearch` and `model`), and the sentence transformer is loaded once, on the first search that
needs it, instead of at start (the import and the start load nothing; the API's `/live` answers at once).

`MODEL` and `SEARCH_ENGINE` are module attributes (the tests put invented ones in them); `get_model()` and
`get_client()` fill them when they are empty. `app` (the old module's name for the application) is made on first use:
an application of this module alone, for the old service's own tests.
"""

from __future__ import annotations

import os
import sys
import threading
import time
from typing import Any, Callable, Iterable

from fastapi import APIRouter, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from loguru import logger

from ..common import service_auth
from . import bundle_sheet, index_meta
from .search_ops import SearchFailed, search_color_mapping, search_fused
from .settings import SettingsError
from .utils import get_settings, load_model, search_engine_client


# The log keeps no text users typed and no secrets (a product decision): the default sink is INFO and up (the searched
# word is a DEBUG line), and a traceback never prints the values of variables (loguru's `diagnose` would print, for
# example, the service token's secret). LOG_LEVEL=DEBUG brings the words back for local debugging.
def configure_log(sink=sys.stderr) -> int:
    logger.remove()
    return logger.add(sink, level=os.getenv("LOG_LEVEL", "INFO").strip().upper() or "INFO", diagnose=False)


# The sentence transformer and the Elasticsearch client, made on first use (`get_model`, `get_client`).
MODEL = None
SEARCH_ENGINE = None
_lock = threading.Lock()


def get_model():
    """The sentence transformer: loaded once, by the first caller (the others wait for it), then kept."""
    global MODEL
    if MODEL is None:
        with _lock:
            if MODEL is None:
                started = time.monotonic()
                MODEL = load_model()
                logger.info(f"sentence transformer loaded in {time.monotonic() - started:.1f} s")
    return MODEL


def get_client():
    global SEARCH_ENGINE
    if SEARCH_ENGINE is None:
        with _lock:
            if SEARCH_ENGINE is None:
                SEARCH_ENGINE = search_engine_client()
    return SEARCH_ENGINE


def find_bundles(word: str, limit: int):
    """The best bundles for a word, by the normalised fusion of BM25 and the vector search."""
    settings = get_settings()
    return search_fused(word=word, model=get_model(), client=get_client(), limit=limit,
                        index_name=settings.manual_mapping, no_match=settings.search_no_match,
                        weight=settings.search_fusion_weight)


# Input limits of /search_osm_tag_v2. Callers ask for 1 (NLP, frontend) or 5 (chat).
MAX_LIMIT = 50
MAX_WORD_LENGTH = 200


def load_dependencies() -> None:
    """The old service's start. Nothing is loaded here any more (the model and the client come on first use); a
    secret that cannot sign a token still stops the start."""
    problem = service_auth.startup_problem()
    if problem:
        raise RuntimeError(problem)


def error_response(status_code: int, error_type: str, message: str) -> JSONResponse:
    """An error as the other SPOT services answer it: status, errorType, and a message that
    starts with the errorType."""
    return JSONResponse(status_code=status_code, content={
        "status": "error", "errorType": error_type, "message": f"{error_type}: {message}"})


def _search_failed(exc: Exception) -> bool:
    if isinstance(exc, SearchFailed):
        return True
    if "elasticsearch" not in sys.modules:
        return False
    from elasticsearch import ApiError, TransportError
    return isinstance(exc, (ApiError, TransportError))


class TagSearchRoute(APIRoute):
    """The tag search's own error bodies on its own routes (the other modules answer theirs differently): a request
    that does not fit is a 422 `invalidInput`, Elasticsearch failing a 503 `searchUnavailable`, anything else a 500
    `internalError`."""

    def get_route_handler(self) -> Callable:
        handler = super().get_route_handler()

        async def guarded(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError as exc:
                problems = "; ".join(
                    f"{'.'.join(str(part) for part in error['loc'][1:]) or 'request'}: {error['msg']}"
                    for error in exc.errors())
                return error_response(status.HTTP_422_UNPROCESSABLE_ENTITY, "invalidInput", problems)
            except HTTPException:
                raise
            except Exception as exc:  # noqa: BLE001 - every failure has the service's body
                if _search_failed(exc):
                    logger.error(f"{request.url.path}: Elasticsearch failed: {type(exc).__name__}: {exc}")
                    return error_response(status.HTTP_503_SERVICE_UNAVAILABLE, "searchUnavailable",
                                          f"the search index did not answer ({type(exc).__name__})")
                logger.opt(exception=exc).error(f"{request.url.path}: unexpected error")
                return error_response(status.HTTP_500_INTERNAL_SERVER_ERROR, "internalError",
                                      f"{type(exc).__name__} (see the service log)")

        return guarded


router = APIRouter(route_class=TagSearchRoute)


@router.get("/search_osm_tag_v2")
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
        This endpoint uses a custom search engine and the sentence transformer (loaded on the first search) to perform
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


@router.get("/bundles")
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


@router.get("/bundles/{bundle_id}")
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


@router.get("/color_mapping")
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
    return search_color_mapping(word=color, client=get_client(), index_name=get_settings().color_mapping, limit=1)


def _check_elasticsearch() -> str:
    """Confirm Elasticsearch answers and still holds the mapping index. The timeout goes through .options():
    in elasticsearch-py 8 the generated API methods do not take request_timeout as a keyword argument."""
    settings = get_settings()
    client = get_client().options(request_timeout=settings.health_timeout)
    if not client.ping():
        raise RuntimeError("ping failed")
    if not client.indices.exists(index=settings.manual_mapping):
        raise RuntimeError(f"index '{settings.manual_mapping}' is missing")
    return f"reachable, index '{settings.manual_mapping}' present"


def _check_model() -> str:
    """The sentence transformer embeds words as the index's vectors were made. Loaded on the first search, so a
    health check does not load it (that would take longer than its deadline): until then it says so."""
    if MODEL is None:
        return "not loaded yet (it loads on the first search)"
    settings = get_settings()
    meta = index_meta.read_meta(get_client().options(request_timeout=settings.health_timeout), settings.manual_mapping)
    problem = index_meta.model_problem(meta, MODEL)
    if problem:
        raise RuntimeError(problem)
    return "sentence transformer loaded" + ("" if meta.get("probe") else " (the index records no model)")


class TagSearchModule:
    """`create_app([TagSearchModule()])`: the routes above and the health checks `elasticsearch` and `model`."""

    name = "tagsearch"

    def startup_problems(self, ctx) -> list[str]:
        try:
            get_settings()
        except SettingsError as exc:
            return [str(exc)]
        return []

    def mount(self, app: FastAPI, ctx) -> None:
        configure_log()
        app.include_router(router)

    def health_checks(self, ctx) -> Iterable[tuple[str, Callable[[], Any], bool]]:
        return [("elasticsearch", _check_elasticsearch, True), ("model", _check_model, True)]


_app: FastAPI | None = None


def __getattr__(name: str):
    """`main.app`: this module alone as an application, made on first use (the old service's own tests use it)."""
    global _app
    if name == "app":
        if _app is None:
            from ..app import create_app
            _app = create_app([TagSearchModule()])
        return _app
    raise AttributeError(name)
