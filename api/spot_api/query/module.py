"""The query as a module of the API (`create_app([QueryModule()])`), without importing the driver or the SQL builder.

The routes are registered with thin functions that import `main` (psycopg2, shapely, the schema) on the first request, so
that importing `spot_api.main` and creating the application load nothing, as the API's design asks.
"""

from __future__ import annotations

from typing import Any, Callable, Iterable

from fastapi import Depends, FastAPI, Request, Response
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.gzip import GZipMiddleware

from .answers import FlaskJSON, RawBody, http_error_response, read_body

PATHS = ("/validate-spot-query", "/get-pg-query", "/run-spot-query")


def _route(path: str) -> Callable:
    def route(raw: RawBody = Depends(read_body)):
        from . import main
        return main.HANDLERS[path](raw)

    route.__name__ = path.strip("/").replace("-", "_")
    return route


class GzipOnPaths:
    """The old service compressed its answers for a client that asks (Flask-Compress: from 500 bytes, level 6), and a
    search's answer can be large; the three paths keep that. Other paths are left as they are (the other services did
    not compress)."""

    def __init__(self, app, paths: tuple[str, ...] = PATHS) -> None:
        self.app, self.paths = app, paths
        self.gzip = GZipMiddleware(app, minimum_size=500, compresslevel=6)

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope.get("path") in self.paths:
            await self.gzip(scope, receive, send)
        else:
            await self.app(scope, receive, send)


class QueryModule:
    """The three routes, and the health check `database`.

    The unknown path, the wrong method and a body that is not JSON were JSON answers in the old service (the HTML pages
    of the web framework are not for an API). In the one API that holds for this module's own paths; `standalone=True`
    (the old tests' application: this module alone) makes it hold for every path.
    """

    name = "query"

    def __init__(self, standalone: bool = False) -> None:
        self.standalone = standalone

    def startup_problems(self, ctx) -> list[str]:
        from . import main
        main.old_setting_names()
        try:
            main.check_env_vars()
        except EnvironmentError as exc:
            return [str(exc)]
        from .lib.database import pool_maximum
        try:
            pool_maximum()
        except ValueError as exc:
            return [str(exc)]
        return []

    def mount(self, app: FastAPI, ctx) -> None:
        for path in PATHS:
            app.add_api_route(path, _route(path), methods=["POST"], response_class=FlaskJSON)
        app.add_exception_handler(StarletteHTTPException, self._http_error)
        app.add_middleware(GzipOnPaths, paths=PATHS)
        app.state.query_standalone = self.standalone

    def health_checks(self, ctx) -> Iterable[tuple[str, Callable[[], Any], bool]]:
        def database() -> str:
            from . import main
            return main._check_database(ctx.settings().health_timeout)

        return [("database", database, True)]

    @staticmethod
    async def _http_error(request: Request, exc: StarletteHTTPException) -> Response:
        if request.app.state.query_standalone or request.url.path in PATHS:
            return http_error_response(exc.status_code)
        from fastapi.exception_handlers import http_exception_handler
        return await http_exception_handler(request, exc)
