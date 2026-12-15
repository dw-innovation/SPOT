"""The benchmark's own checks of layers 1 (data), 2 (tag list) and 4 (each service alone), and the
regression cases of every bug fixed so far.

A case is a small function that checks one thing with invented input (or the frozen extracts) and
raises `CaseFailed` (or an AssertionError) with a one-line reason when it does not hold. It names
the layer, the part of SPOT it checks and, for a regression case, the IDs of the bugs it guards
(`QA1`, `NLP1`, `CAP-bug1`, ...), so the summary can say which bug came back. Cases that need
something absent (the stack, the extracts, the NLP with the stand-in hub, Node) are skipped with the
reason, never failed.

    from spotbench.cases import case
    @case("query-api-qa1-height-equals", layer=4, target="query API", bugs=("QA1",), needs=("stack",))
    def _(ctx):
        ...

`spotbench.cases.unit` adds the bugs whose cheapest check is a unit test that already exists in a
repository (the editor's ids, the error records, the scorer, ...): those tests are run by file and
named by ID the same way.
"""

from __future__ import annotations

import time
import traceback
from dataclasses import dataclass, field
from typing import Callable


class CaseFailed(AssertionError):
    """A check that does not hold; the message is the one-line reason shown in the summary."""


class CaseSkipped(Exception):
    """A check that cannot run here (the reason is shown, the case is not counted as failed)."""


@dataclass
class Case:
    name: str
    layer: int
    target: str
    title: str
    fn: Callable
    bugs: tuple[str, ...] = ()
    needs: tuple[str, ...] = ()


@dataclass
class Result:
    name: str
    layer: int
    target: str
    title: str
    bugs: tuple[str, ...]
    status: str                  # "pass" | "fail" | "skip"
    detail: str = ""
    seconds: float = 0.0

    def as_dict(self) -> dict:
        return {"name": self.name, "layer": self.layer, "target": self.target, "title": self.title,
                "bugs": list(self.bugs), "status": self.status, "detail": self.detail,
                "seconds": round(self.seconds, 2)}


REGISTRY: list[Case] = []
MODULES = ("data", "taglist", "query_api", "tag_search", "nlp", "chat", "frontend", "service_auth")


def case(name: str, *, layer: int, target: str, bugs: tuple[str, ...] = (), needs: tuple[str, ...] = (),
         title: str | None = None):
    """Registers a check. The docstring's first line (or `title`) says what it checks."""
    def register(fn):
        doc = (fn.__doc__ or "").strip().splitlines()
        REGISTRY.append(Case(name, layer, target, title or (doc[0] if doc else name), fn, tuple(bugs), tuple(needs)))
        return fn
    return register


def check(condition, reason: str) -> None:
    if not condition:
        raise CaseFailed(reason)


def all_cases() -> list[Case]:
    import importlib
    for module in MODULES:   # importing a module registers its cases
        importlib.import_module(f"{__name__}.{module}")
    names = [c.name for c in REGISTRY]
    duplicates = {n for n in names if names.count(n) > 1}
    if duplicates:
        raise RuntimeError(f"case names used twice: {sorted(duplicates)}")
    return list(REGISTRY)


def select(cases: list[Case], layers=None, targets=None, bugs=None, names=None) -> list[Case]:
    out = []
    for c in cases:
        if layers and c.layer not in layers:
            continue
        if targets and c.target not in targets:
            continue
        if bugs and not set(bugs) & set(c.bugs):
            continue
        if names and not any(n in c.name for n in names):
            continue
        out.append(c)
    return out


def run(cases: list[Case], ctx, log=None) -> list[Result]:
    results = []
    for c in cases:
        missing = next((reason for reason in (ctx.missing(need) for need in c.needs) if reason), None)
        if missing:
            results.append(Result(c.name, c.layer, c.target, c.title, c.bugs, "skip", missing))
            continue
        started = time.monotonic()
        try:
            detail = c.fn(ctx) or ""
            status = "pass"
        except CaseSkipped as skipped:
            status, detail = "skip", str(skipped)
        except AssertionError as failed:
            status, detail = "fail", str(failed) or "assertion failed"
        except Exception as error:  # a case that crashes is a failure of what it checks, with the reason
            status = "fail"
            where = traceback.extract_tb(error.__traceback__)[-1]
            detail = f"{type(error).__name__}: {error} ({where.filename.rsplit('/', 1)[-1]}:{where.lineno})"
        result = Result(c.name, c.layer, c.target, c.title, c.bugs, status, " ".join(str(detail).split())[:400],
                        time.monotonic() - started)
        results.append(result)
        if log and status == "fail":
            log(f"{c.name}: FAIL {result.detail}")
    return results


def layer_verdict(results: list[dict], layer: int, known: frozenset | set = frozenset()) -> tuple[str, str]:
    """(status, text) of one layer from its results: ❌ when a case failed (named with its IDs),
    ✅ when every case that could run passed, ➖ when none could run. A case named in `known` (the
    committed known-failures.txt) that fails is counted and named, and does not fail the layer; one
    that is not in it does."""
    mine = [r for r in results if r["layer"] == layer]
    if not mine:
        return "none", "no cases"
    ran = [r for r in mine if r["status"] != "skip"]
    failed = [r for r in ran if r["status"] == "fail" and r["name"] not in known]
    expected = [r for r in ran if r["status"] == "fail" and r["name"] in known]
    skipped = len(mine) - len(ran)
    if not ran:
        reasons = sorted({r["detail"] for r in mine})
        return "none", f"{len(mine)} cases not run: " + "; ".join(reasons[:2])
    text = f"{len(ran) - len(failed) - len(expected)} of {len(ran)} cases pass"
    if skipped:
        text += f", {skipped} not run"
    if expected:
        text += f", {len(expected)} known failures (known-failures.txt)"
    if failed:
        names = ", ".join(f"{r['name']}" + (f" ({'/'.join(r['bugs'])})" if r["bugs"] else "") for r in failed[:6])
        return "fail", text + f"; failing: {names}" + (" ..." if len(failed) > 6 else "")
    return "ok", text
