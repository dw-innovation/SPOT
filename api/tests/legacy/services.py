"""The old services' own tests, to run against the API (while the services move in).

Each of the four services has a folder with a test suite that imports the service's modules by their old, clashing
names (`main`, `app`, `service_auth`, `health`, `lib`, `spot_chat`...). They cannot share one pytest process, so each
suite runs on its own (`python tests/legacy/run.py <service>`), from the service's folder, with a plugin
(`legacy_shim`) that points the old names at the API's modules. A service that has not moved in yet has no aliases:
its suite runs against its own code, which is the baseline the move is compared with. When a step moves a service in,
it fills the service's `ALIASES` (old module name -> `spot_api` module) and the same suite then tests the API.

`pytest_args` are what the root workflow of the service runs; `python` is the version of that workflow.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Legacy:
    folder: str                       # relative to the repository root: the working directory of the old workflow
    pytest_args: tuple[str, ...]
    python: str
    aliases: dict[str, str] = field(default_factory=dict)  # old module name -> spot_api module


SERVICES: dict[str, Legacy] = {
    "tagsearch": Legacy("apis/osmtagsearch", ("-q",), "3.11", {
        # the service's modules, under the names its tests import them by (the order matters: the first match wins)
        "main": "spot_api.tagsearch.main",
        "service_auth": "spot_api.common.service_auth",
        "app.search_engine.index": "build_index.index",
        "app.search_engine.index_colors": "build_index.index_colors",
        "app.search_engine.reindex": "build_index.reindex",
        "app.search_engine": "spot_api.tagsearch",
        "search_engine": "spot_api.tagsearch",
    }),
    "query": Legacy("apis/osmquery/app", ("-q", "tests"), "3.11"),
    "nlp": Legacy("apis/kid2-spot-central-nlp-api", ("-q", "tests"), "3.12"),
    "chat": Legacy("apis/chatapi", ("-q",), "3.12"),
}
