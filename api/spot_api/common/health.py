"""Health that adds up the modules.

Each module registers its checks under its own name (`HealthRegistry.add("tagsearch", "elasticsearch", fn)`); a
check is a plain function or a coroutine function that returns a short detail text and raises when the dependency
is not usable. `report()` runs all of them at the same time, each bounded by the timeout, and never raises: a
health route that can hang is worse than none (the lesson of the Elasticsearch outage, in the NLP's `health.py`).

The report keeps the NLP's shape for one check (`ok`, `latencyMs`, `detail`, `critical`) and groups them by module:

    {"status": "ok" | "degraded", "timestamp": ..., "durationMs": ..., "checks": {"elasticsearch": {...}},
     "modules": {"tagsearch": {"status": "ok", "checks": {"elasticsearch": {...}}}}, "warnings": [...]}

Only a failed critical check makes the status "degraded" (and the route 503); a failed other check is a warning
("module.check"). A module with no check is listed with status "ok" and no checks.
"""

from __future__ import annotations

import asyncio
import inspect
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable

from .logs import get_logger

log = get_logger("health")


@dataclass(frozen=True)
class Check:
    module: str
    name: str
    run: Callable[[], Any]
    critical: bool = True


class HealthRegistry:
    def __init__(self) -> None:
        self._checks: list[Check] = []
        self._modules: list[str] = []
        self._extras: list[tuple[str, Callable[[], Any]]] = []

    def add_module(self, module: str) -> None:
        if module not in self._modules:
            self._modules.append(module)

    def add(self, module: str, name: str, run: Callable[[], Any], critical: bool = True) -> None:
        self.add_module(module)
        self._checks.append(Check(module, name, run, critical))

    def add_extra(self, key: str, run: Callable[[], Any], override: bool = False) -> None:
        """A top-level key of the report that a module keeps from its old service's body (the NLP's `prompt`, `stores`
        and `model`). `run` is a function or a coroutine function; it never raises into the report (an error becomes
        `{"error": ...}`) and is bounded by the same timeout as a check. A key that two modules both keep goes to the one
        that adds it with `override` (the chat's `model`: the website reads it as the chat's model name), whatever the
        order of the modules; otherwise to the first."""
        for i, (known, _) in enumerate(self._extras):
            if known == key:
                if override:
                    self._extras[i] = (key, run)
                return
        self._extras.append((key, run))

    @property
    def modules(self) -> tuple[str, ...]:
        return tuple(self._modules)

    async def _run(self, check: Check, timeout: float) -> dict:
        started = time.monotonic()
        try:
            if inspect.iscoroutinefunction(check.run):
                detail = await asyncio.wait_for(check.run(), timeout=timeout)
            else:
                detail = await asyncio.wait_for(asyncio.to_thread(check.run), timeout=timeout)
            ok = True
        except asyncio.TimeoutError:
            ok, detail = False, f"TimeoutError: no answer in {timeout:g} s"
        except Exception as exc:  # noqa: BLE001 - a failed check is a result, not an error
            ok, detail = False, f"{type(exc).__name__}: {exc}"
        if not ok:
            log.warning("health check %s.%s failed: %s", check.module, check.name, detail)
        return {"ok": ok, "latencyMs": int((time.monotonic() - started) * 1000), "detail": detail,
                "critical": check.critical}

    async def _extra(self, run: Callable[[], Any], timeout: float) -> Any:
        try:
            if inspect.iscoroutinefunction(run):
                return await asyncio.wait_for(run(), timeout=timeout)
            return await asyncio.wait_for(asyncio.to_thread(run), timeout=timeout)
        except asyncio.TimeoutError:
            return {"error": f"no answer in {timeout:g} s"}
        except Exception as exc:  # noqa: BLE001
            return {"error": f"{type(exc).__name__}: {exc}"}

    async def report(self, timeout: float = 5.0) -> tuple[dict, bool]:
        """The report and whether the service is healthy (every critical check passed)."""
        started = time.monotonic()
        results, extras = await asyncio.gather(asyncio.gather(*(self._run(c, timeout) for c in self._checks)),
                                               asyncio.gather(*(self._extra(run, timeout) for _, run in self._extras)))
        modules: dict[str, dict] = {m: {"status": "ok", "checks": {}} for m in self._modules}
        warnings: list[str] = []
        healthy = True
        for check, result in zip(self._checks, results):
            entry = modules[check.module]
            entry["checks"][check.name] = result
            if not result["ok"]:
                if check.critical:
                    healthy = False
                    entry["status"] = "degraded"
                else:
                    warnings.append(f"{check.module}.{check.name}")
        # The old services' body had one flat `checks` (the NLP's and the tag search's); it stays, so a reader of
        # `checks.model` or `checks.elasticsearch` still finds them. A name two modules both have is told apart as
        # "module.name".
        names = [c.name for c in self._checks]
        flat = {(c.name if names.count(c.name) == 1 else f"{c.module}.{c.name}"): modules[c.module]["checks"][c.name]
                for c in self._checks}
        report: dict[str, Any] = {
            "status": "ok" if healthy else "degraded",
            "timestamp": f"{datetime.now().astimezone():%Y-%m-%dT%H:%M:%S%z}",
            "durationMs": int((time.monotonic() - started) * 1000),
            "checks": flat,
            "modules": modules,
        }
        for (key, _), value in zip(self._extras, extras):
            report[key] = value
        if warnings:
            report["warnings"] = warnings
        return report, healthy
