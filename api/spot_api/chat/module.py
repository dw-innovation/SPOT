"""The chat as a module of the API (`create_app([ChatModule()])`), without importing the model client or the tag list.

The two routes are the old `POST /chat` and `POST /validate`, behind the chat's own key (`SPOT_API_KEY`) or a service token
(`check_key`), not behind the shared token check: they are listed in `own_auth_paths`, so the middleware leaves them to the
chat. The error bodies, the 422 and the body-size limit are the chat's on these two paths only; elsewhere the other modules'
(or the framework's) answers stand, so each handler passes any other path on to the handler that was there before it.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Iterable

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from .models import ChatRequest, ChatResponse, ValidateRequest, ValidateResponse

PATHS = ("/chat", "/validate")


class ChatModule:
    name = "chat"
    own_auth_paths = PATHS

    def __init__(self, standalone: bool = False, main=None) -> None:
        self.standalone = standalone
        self._main = main  # the module that made the application, when it is not the package's current `main` (see `main.app`)

    @property
    def main(self):
        if self._main is None:
            from . import main
            return main
        return self._main

    def startup_problems(self, ctx) -> list[str]:
        return self.main.startup_problems()

    def mount(self, app: FastAPI, ctx) -> None:
        def chat(request: ChatRequest, http: Request, x_api_key: str | None = Header(default=None),
                 x_spot_user: str | None = Header(default=None),
                 authorization: str | None = Header(default=None)) -> ChatResponse:
            """One chat turn: runs the tools and returns the updated query and reply."""
            return self.main.chat(request, http, x_api_key, x_spot_user, authorization)

        def validate(request: ValidateRequest, x_api_key: str | None = Header(default=None),
                     authorization: str | None = Header(default=None)) -> ValidateResponse:
            """Check and normalise a query the user edited by hand (or in a graph editor)."""
            return self.main.validate(request, x_api_key, authorization)

        # sync functions: FastAPI runs them in its thread pool, as before (a turn makes blocking model calls)
        app.add_api_route("/chat", chat, methods=["POST"], response_model=ChatResponse)
        app.add_api_route("/validate", validate, methods=["POST"], response_model=ValidateResponse)
        app.state.chat_standalone = self.standalone
        for cls in (HTTPException, StarletteHTTPException):
            app.add_exception_handler(cls, self._http_error(self, app.exception_handlers.get(cls) or http_exception_handler))
        app.add_exception_handler(RequestValidationError, self._validation_error(
            self, app.exception_handlers.get(RequestValidationError) or request_validation_exception_handler))

        async def limit_body_size(request: Request, call_next):
            return await self.main.limit_body_size(request, call_next)

        app.middleware("http")(limit_body_size)
        ctx.services["query"] = _query_interface()

    def health_checks(self, ctx) -> Iterable[tuple[str, Callable[[], Any], bool]]:
        return []

    def health_extras(self, ctx) -> Iterable[tuple[str, Callable[[], Any]]]:
        """The old `/health` body's chat keys, beside the API's own. `model` is the chat's model name, as in the old body:
        the website's `/api/chatModel` reads it from the chat's `/health` for the note above the chat, so it wins over the
        NLP's `model` (which is also `nlpModel`); `chatModel` says the same. What the old body showed in debug mode only
        (SPOT_DEBUG) is one object, `chatDebug`."""
        extras = [("chat", lambda: self.main.health()["chat"]), ("model", lambda: self.main.health()["model"], True),
                  ("chatModel", lambda: self.main.health()["model"])]
        if _debug_in_environment():
            extras.append(("chatDebug", lambda: {k: v for k, v in self.main.health().items()
                                                 if k not in ("status", "chat", "model")}))
        return extras

    async def startup(self, ctx) -> None:
        """What the old import did: the log of the chat's own logger goes where the API's goes."""
        from ..common.logs import ROOT
        chat_log = logging.getLogger("spot.api")
        base = logging.getLogger(ROOT)
        for handler in base.handlers:
            if handler not in chat_log.handlers:
                chat_log.addHandler(handler)
        chat_log.setLevel(base.level)
        chat_log.propagate = False

    @staticmethod
    def _http_error(module, previous):
        async def handler(request: Request, exc):
            if request.app.state.chat_standalone or request.url.path in PATHS:
                return await module.main.http_error(request, exc)
            return await previous(request, exc)

        return handler

    @staticmethod
    def _validation_error(module, previous):
        async def handler(request: Request, exc: RequestValidationError):
            if request.app.state.chat_standalone or request.url.path in PATHS:
                return await module.main.validation_error(request, exc)
            return await previous(request, exc)

        return handler


def _debug_in_environment() -> bool:
    import os
    return os.getenv("SPOT_DEBUG", "").strip().lower() in ("1", "true", "yes")


def _query_interface():
    from .. import query
    return query
