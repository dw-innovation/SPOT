"""The old services' own tests, run against the API.

Each of the four services had a test suite that imports the service's modules by their old, clashing names (`main`,
`app`, `service_auth`, `health`, `lib`, `spot_chat`...). The suites live in `tests/legacy/<service>/` (the old services'
code is gone). They cannot share one pytest process, so each runs on its own (`python tests/legacy/run.py <service>`),
from its folder, with a plugin (`legacy_shim`) that points the old names at the API's modules (`aliases`: old module name
-> `spot_api` module).

`pytest_args` are what the root workflow of the service runs; `python` is the version of that workflow.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Legacy:
    folder: str                       # relative to the repository root: the suite's folder (its tests, its conftest, its pytest.ini)
    pytest_args: tuple[str, ...]
    python: str
    aliases: dict[str, str] = field(default_factory=dict)  # old module name -> spot_api module
    deselect: tuple[str, ...] = ()  # tests that cannot run against the API, each with its reason where it is listed
    compat: str = ""              # a module of this folder that makes the API's application look like the old one (see shim)
    fresh: str = ""               # the package whose modules are made again when the old tests import a service anew (see shim)
    paths: tuple[str, ...] = ()   # folders (relative to the repository root) put on the import path: the scripts the suite tests


SERVICES: dict[str, Legacy] = {
    "tagsearch": Legacy("api/tests/legacy/tagsearch", ("-q",), "3.11", {
        # the service's modules, under the names its tests import them by (the order matters: the first match wins)
        "main": "spot_api.tagsearch.main",
        "service_auth": "spot_api.common.service_auth",
        "app.search_engine.index": "build_index.index",
        "app.search_engine.index_colors": "build_index.index_colors",
        "app.search_engine.reindex": "build_index.reindex",
        "app.search_engine": "spot_api.tagsearch",
        "search_engine": "spot_api.tagsearch",
        "bundle_sheet_cli": "spot_api.tagsearch.bundle_sheet_cli",
        "app": "spot_api.tagsearch",
    }),
    "query": Legacy("api/tests/legacy/query", ("-q", "tests"), "3.11", {
        # the order matters: the first match wins. The old tests use Flask's `g` and application context: `flask`
        # is a stand-in made of the API's request state (query_compat)
        "app": "spot_api.query.main",
        "service_auth": "spot_api.common.service_auth",
        "lib": "spot_api.query.lib",
        "flask": "query_compat",
    }, compat="query_compat", deselect=(
        # starts the OLD module in a child process (`import app` without a secret): the API refuses that start in
        # its lifespan, and its own test (tests/test_query.py) says so
        "tests/test_service_auth_fe1.py::test_the_service_does_not_start_without_a_secret",
    )),
    "nlp": Legacy("api/tests/legacy/nlp", ("-q", "tests"), "3.12", {
        # the order matters: the first match wins. `app.x` (the tests' `from app import adopt_generation`) is the package
        "main": "spot_api.nlp.main",
        "service_auth": "spot_api.common.service_auth",
        "health": "spot_api.nlp.health",
        "llmhub_inference": "spot_api.nlp.llmhub_inference",
        "adopt_generation": "spot_api.nlp.adopt_generation",
        "imr_check": "spot_api.nlp.imr_check",
        "disk_limit": "spot_api.nlp.disk_limit",
        "log_consent": "spot_api.nlp.log_consent",
        "yaml_parser": "spot_api.nlp.yaml_parser",
        "distances": "spot_api.nlp.distances",
        "opening_hours": "spot_api.nlp.opening_hours",
        "app": "spot_api.nlp",
    }, compat="nlp_compat", fresh="spot_api.nlp:main", deselect=(
        # a setting that cannot be read raised ValueError when the old module was imported; in the API nothing raises at
        # import, `startup_problems()` lists all of them and the start is refused (tests/test_nlp.py says so)
        "tests/test_budgets_27a.py::test_a_junk_number_setting_stops_the_start",
        "tests/test_disk_limit_23.py::test_a_junk_limit_stops_the_start",
        # the old module's own /health route (`main.run_health_checks`, `health.TIMEOUT_SECONDS`); in the API /health is the
        # one route that adds the modules' checks up, with the NLP's `stores` and `prompt` (tests/test_nlp.py)
        "tests/test_disk_limit_23.py::test_the_health_report_lists_the_store",
        "tests/test_disk_limit_23.py::test_a_store_that_does_not_answer_holds_up_health_only_briefly",
        "tests/test_endpoint_errors.py::test_health_names_the_prompt",
        # the tag search over HTTP (`SEARCH_ENDPOINT`, a client per event loop, its TLS check, an answer that is not JSON):
        # it is a Python call in the API (tests/test_nlp.py: a failure or a timeout is a TagSearchError, a 503)
        "tests/test_fail_fast_23.py::test_a_tag_search_answer_that_is_not_json_is_a_503_not_a_502",
        "tests/test_fail_fast_23.py::test_an_unset_search_endpoint_is_a_503",
        "tests/test_tag_lookups_nlp22.py::test_lookups_share_one_client_that_checks_tls",
        "tests/test_tag_lookups_nlp22.py::test_the_default_client_verifies_certificates",
        # reads the prompt beside the module's file; the prompt stays in the old folder (tests/test_nlp.py reads it by
        # `assets.prompt_file()` and checks its hash)
        "tests/test_opening_hours_capc4.py::test_the_prompt_teaches_the_need_and_no_longer_refuses_open_right_now",
    )),
    "chat": Legacy("api/tests/legacy/chat", ("-q",), "3.12", {
        # the order matters: the first match wins. The tests import `api` (the module with the routes) and the package
        # `spot_chat`; its `service_auth` and the tag search's client are the API's
        "spot_chat.service_auth": "spot_api.common.service_auth",
        "service_auth": "spot_api.common.service_auth",
        "image_lab": "spot_api.chat.image_lab",
        "spot_chat": "spot_api.chat",
        "api": "spot_api.chat.main",
    }, compat="chat_compat", fresh="spot_api.chat:api:alone", paths=("api/tools/chat",), deselect=(
        # the old module's own /health route and its body ({"status", "chat", "model"} and, in debug mode, more); in the API
        # /health is the one route that adds the modules up, with the chat's keys beside the others (`chat`, `model`, `chatModel` and,
        # with SPOT_DEBUG in the environment at start, `chatDebug`; tests/test_chat.py says so)
        "tests/test_api.py::test_health",
        "tests/test_api.py::test_internals_are_hidden_without_debug",
        "tests/test_interface_session36.py::test_health_names_the_model_without_debug",
        # starts a child process that imports the old file (`import api`) with a wrong SPOT_GUARD_MODE; in the API nothing
        # raises at import: `startup_problems()` names the setting and the start is refused (tests/test_chat.py)
        "tests/test_guard_block.py::test_a_wrong_mode_stops_the_start",
        # the tag search's HTTP client (an address, a cache, a back-off after a failure, urllib's urlopen): the search is a
        # Python call in the API, with the same cache and back-off (tests/test_chat.py)
        "tests/test_search_and_guidelines.py::test_tag_search_client_caches_and_backs_off",
    )),
}
