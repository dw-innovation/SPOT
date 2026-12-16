"""`spot_api.web`: the website's server routes that moved into the API (the monorepo plan's decision 8).

Sign-in stays next-auth in the website (its pages, the email code, the shared accounts); the website forwards
`/api/*` except `/api/auth/*` to the API (a rewrite in `frontend/next.config.js`), so the browser and the app keep
their URLs and send the session cookie with every call. These routes check that cookie themselves (`session.py`),
never a service token: the module claims the paths under `/api/` from the shared token check.

Settings, read when the API starts (the website's names, which it also still reads):

- `NEXTAUTH_SECRET` (else `AUTH_SECRET`) and `NEXTAUTH_URL`: the same values as the website's. Without a secret no
  one is signed in and the routes that need a session answer 500, as the website's did; the start says so in the log.
- `MONGODB_URI`, `MONGODB_DBNAME`, `MONGODB_MAX_POOL_SIZE`, `MONGODB_SERVER_SELECTION_TIMEOUT_MS`; `SESSION_TTL_DAYS`,
  `ERROR_RECORD_TTL_DAYS`, `REQUEST_LOG_TTL_DAYS`; `LOG_DISK_LIMIT`, `LOG_PRUNE_INTERVAL_SECONDS` (see `store.py`).
- `APP_SALT` and `TEST_ACCOUNTS` (the pseudonymous user id), `REQUEST_LOG` (whether an error record keeps text),
  `VERCEL_GIT_COMMIT_SHA` (the commit an error record names).

A junk disk limit, retention or Mongo number stops the start with its name, as it stopped the website's.
"""

from __future__ import annotations

import logging
import os
import time
from typing import Any, Callable, Mapping

from fastapi import FastAPI, Request

from . import upstream
from .routes import PATHS as SESSION_PATHS, Web, router
from .session import SessionSettings
from .store import WebStore, start_problems

log = logging.getLogger("spot.api.web")

# The website's security headers (frontend/next.config.js SECURITY_HEADERS). Next sends them on its own answers but not on
# an answer it forwards from the API, so the API sends them on every answer under /api/, as the website's routes had them.
SECURITY_HEADERS = (
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "strict-origin-when-cross-origin"),
    ("X-Frame-Options", "DENY"),
    ("Content-Security-Policy", "frame-ancestors 'none'"),
    ("Permissions-Policy", "camera=(), microphone=(), payment=(), usb=(), geolocation=(self)"),
    ("Strict-Transport-Security", "max-age=63072000; includeSubDomains"),
)


class WebModule:
    name = "web"
    # every path under /api/ answers to the sign-in session, never to a service token (an unknown one is a 404)
    own_auth_prefixes = ("/api/",)
    paths = SESSION_PATHS + upstream.PATHS

    def __init__(self, env: Mapping[str, str] | None = None, client_factory: Callable[..., Any] | None = None,
                 clock: Callable[[], float] = time.time, **hooks: Any) -> None:
        self._env = env
        self._factory = client_factory
        self._clock = clock
        self._hooks = hooks  # for the tests: query_run, dispatch, http, searcher (see upstream.Upstream)
        self.web: Web | None = None
        self.upstream: upstream.Upstream | None = None
        self.app: FastAPI | None = None
        self.ctx = None

    def environment(self) -> Mapping[str, str]:
        return dict(os.environ if self._env is None else self._env)

    def configure(self) -> Web:
        """Reads the settings (at the start; a test may call it again)."""
        env = self.environment()
        if self.web is not None:
            self.web.store.close()
        self.web = Web(env=env, session_settings=SessionSettings.load(env), store=WebStore(env, self._factory),
                       clock=self._clock)
        return self.web

    def current(self) -> Web:
        return self.web or self.configure()

    # --- the app's hooks ---
    def startup_problems(self, ctx) -> list[str]:
        return start_problems(self.environment())

    async def startup(self, ctx) -> None:
        web = self.configure()
        problem = web.session_settings.problem()
        if problem:
            log.error("the website's routes: %s; the routes that need a sign-in answer 500", problem)
        elif web.session_settings.site is None:
            log.warning("NEXTAUTH_URL is not set: the session cookie is read by its plain name (set it to the site's "
                        "address, as the website has it)")
        if not web.store.uri:
            log.warning("MONGODB_URI is not set: the website's routes cannot store anything")

    async def shutdown(self, ctx) -> None:
        if self.web is not None:
            self.web.store.close()

    def mount(self, app: FastAPI, ctx) -> None:
        self.app, self.ctx = app, ctx
        self.upstream = upstream.Upstream(self.current, lambda: self.app, ctx=lambda: self.ctx, **self._hooks)
        app.include_router(router(self.current))
        app.include_router(upstream.router(lambda: self.upstream))
        # a search's answer can be large: compressed for a client that asks, as the query module's own paths are
        from ..query.module import GzipOnPaths
        app.add_middleware(GzipOnPaths, paths=("/api/queryOSM",))

        @app.middleware("http")
        async def security_headers(request: Request, call_next):
            response = await call_next(request)
            if request.url.path.startswith(self.own_auth_prefixes):
                for name, value in SECURITY_HEADERS:
                    response.headers.setdefault(name, value)
            return response

    def health_checks(self, ctx):
        return ()
