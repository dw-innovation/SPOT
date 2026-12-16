"""The application: one FastAPI object that the modules plug into.

    app = create_app([TagSearchModule(), ...])      # in spot_api/main.py

A module (`spot_api.chat`, `nlp`, `query`, `tagsearch`, later `web`) is an object with a `name`, a
`mount(app, ctx)` that adds its routes (an `APIRouter` keeps its old paths), and an optional
`health_checks(ctx)`. It gets a `Context` with the shared things: the settings, the Mongo store, the health
registry. Modules call each other through plain Python interfaces they put on the context, not over HTTP.

Nothing here runs at import. `create_app()` only builds the object; the settings are read, the logging is set up
and the check of the service token's secret is made when the service starts (the lifespan). A start with a bad
setting stops with all of them named, as the services did one by one at import.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Protocol

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from .common import auth, service_auth
from .common.config import Settings, get_settings
from .common.health import HealthRegistry
from .common.logs import get_logger, setup_logging
from .common.mongo import MongoStore

log = get_logger("app")


@dataclass
class Context:
    settings: Callable[[], Settings]
    mongo: MongoStore
    health: HealthRegistry
    services: dict[str, Any] = field(default_factory=dict)  # what a module offers the others (python interfaces)


class Module(Protocol):
    name: str

    def mount(self, app: FastAPI, ctx: Context) -> None: ...

    def health_checks(self, ctx: Context) -> Iterable[tuple[str, Callable[[], Any], bool]]: ...

    # optional: def startup_problems(self, ctx: Context) -> list[str]   (what stops the start, all named)


def startup_problems(settings: Settings) -> list[str]:
    problems = list(settings.problems)
    auth_problem = service_auth.startup_problem()
    if auth_problem:
        problems.append(auth_problem)
    return problems


def module_problems(modules: Iterable[Module], ctx: "Context") -> list[str]:
    """What the modules refuse to start with (a setting of their own that cannot be read), all of them named."""
    found: list[str] = []
    for module in modules:
        found.extend(getattr(module, "startup_problems", lambda c: [])(ctx))
    return found


def create_app(modules: Iterable[Module] = (), settings: Callable[[], Settings] = get_settings,
               guarded: Callable[[str], bool] | None = None) -> FastAPI:
    ctx = Context(settings=settings, mongo=MongoStore(settings), health=HealthRegistry())
    modules = list(modules)
    own = {path for module in modules for path in getattr(module, "own_auth_paths", ())}  # routes with a check of their own
    # whole trees with a check of their own (the website's /api/: the sign-in session, never a service token)
    own_prefixes = tuple(p for module in modules for p in getattr(module, "own_auth_prefixes", ()))
    if guarded is None and (own or own_prefixes):
        guarded = lambda path: path not in own and not path.startswith(own_prefixes)  # noqa: E731

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        s = settings()
        setup_logging(s.log_level, s.log_file)
        problems = startup_problems(s) + module_problems(modules, ctx)
        if problems:
            raise RuntimeError("the API does not start: " + "; ".join(problems))
        for old in s.aliases_used:
            log.warning("old setting name in use (still read for this release): %s", old)
        for module in modules:
            hook = getattr(module, "startup", None)
            if hook is not None:
                await hook(ctx)
        log.info("started with modules: %s", ", ".join(ctx.health.modules) or "none")
        try:
            yield
        finally:
            for module in reversed(modules):
                hook = getattr(module, "shutdown", None)
                if hook is not None:
                    await hook(ctx)
            ctx.mongo.close()

    app = FastAPI(title="SPOT API", lifespan=lifespan)
    app.state.ctx = ctx
    app.add_middleware(auth.ServiceTokenMiddleware, guarded=guarded)

    @app.get("/health")
    async def health() -> JSONResponse:
        """Open, like the old services' routes. 200 while every critical check passes, else 503."""
        report, healthy = await ctx.health.report(settings().health_timeout)
        return JSONResponse(report, status_code=200 if healthy else 503)

    @app.get("/live")
    async def live() -> JSONResponse:
        """The process answers; no dependency is asked (a container's liveness check)."""
        return JSONResponse({"status": "ok"})

    for module in modules:
        ctx.health.add_module(module.name)
        module.mount(app, ctx)
        for name, run, critical in getattr(module, "health_checks", lambda c: ())(ctx):
            ctx.health.add(module.name, name, run, critical)
        for extra in getattr(module, "health_extras", lambda c: ())(ctx):
            ctx.health.add_extra(*extra)   # (key, run) or (key, run, override)
    return app
