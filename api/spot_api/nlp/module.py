"""The NLP as a module of the API (`create_app([NlpModule()])`), without importing the converter, the LLM client or the
Mongo driver.

The route is declared with the pydantic bodies of `models.py` and calls `main.transform_sentence_to_imr` on the first
request, so importing `spot_api.main` and creating the application load nothing, as the API's design asks.
"""

from __future__ import annotations

from typing import Any, Callable, Iterable

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from .models import HTTPErrorResponse, RequestBody, Response

PATH = "/transform-sentence-to-imr"


class NlpModule:
    """`POST /transform-sentence-to-imr`, and the health checks `tagSearch`, `llmHub` and `mongodb` with the old body's `model`,
    `stores` and `prompt`.

    The old service answered a `HTTPException` of its own routes as `{"status": "error", "message": ...}` with the
    exception's status. In the one API that holds for this module's path; `standalone=True` (the old tests' application: this
    module alone) makes it hold for every path. The handler is for FastAPI's `HTTPException` (what a route raises); the query
    module's is for the framework's own errors of its paths (Starlette's class), so the two do not meet.
    """

    name = "nlp"

    def __init__(self, standalone: bool = False) -> None:
        self.standalone = standalone

    def startup_problems(self, ctx) -> list[str]:
        from . import main
        return main.startup_problems()

    def mount(self, app: FastAPI, ctx) -> None:
        async def transform_sentence_to_imr(body: RequestBody, request: Request = None):
            from . import main
            return await main.transform_sentence_to_imr(body, request)

        transform_sentence_to_imr.__doc__ = "A sentence into an IMR with the LLM hub (see `main.transform_sentence_to_imr`)."
        app.add_api_route(PATH, transform_sentence_to_imr, methods=["POST"], response_model=Response,
                          status_code=status.HTTP_200_OK)
        app.add_exception_handler(HTTPException, self._http_error)
        app.state.nlp_standalone = self.standalone

    def health_checks(self, ctx) -> Iterable[tuple[str, Callable[[], Any], bool]]:
        from . import health
        return [("tagSearch", health.check_tag_search, True), ("llmHub", health.check_llm_hub, True),
                ("mongodb", ctx.mongo.ping, False)]

    def health_extras(self, ctx) -> Iterable[tuple[str, Callable[[], Any]]]:
        def model() -> Any:
            import os
            return os.getenv("LLMHUB_MODEL")

        async def stores():
            from . import main
            return await main.stores_report()

        def prompt():
            from . import main
            return main.prompt_report()

        # `model` is the old body's key; in the one body the chat's model name takes it (the website's note above the chat
        # reads it), so the NLP's is also under `nlpModel`
        return [("model", model), ("nlpModel", model), ("stores", stores), ("prompt", prompt)]

    async def startup(self, ctx) -> None:
        """What the old service did at start: the debug log file, and the index the pruning sorts by (in the background:
        building an index on a large store must not hold up the start)."""
        from . import llmhub_inference, main
        main.bind(ctx.mongo)
        llmhub_inference.setup_debug_log()
        await main.check_secret_and_build_index()

    async def shutdown(self, ctx) -> None:
        from . import main
        await main.close_tag_search_client()

    @staticmethod
    async def _http_error(request: Request, exc: HTTPException) -> JSONResponse:
        if request.app.state.nlp_standalone or request.url.path == PATH:
            return JSONResponse(status_code=exc.status_code,
                                content=jsonable_encoder(HTTPErrorResponse(status="error", message=str(exc.detail))))
        from fastapi.exception_handlers import http_exception_handler
        return await http_exception_handler(request, exc)
