"""The README and .env.example say what the code reads.

The README named a route that does not exist (`/run-osm-query`), `TIMEOUT` was missing from
`.env.example` although the app refuses to start without it, and nothing said that
authentication is off only with `SERVICE_AUTH=off`.
"""

import re
from pathlib import Path

import pytest

API = Path(__file__).resolve().parents[4]
DOCS = API / "docs" / "query"   # the old service's README and .env.example
README = (DOCS / "README.md").read_text(encoding="utf-8")
CODE = "".join(path.read_text(encoding="utf-8") for path in (API / "spot_api" / "query").rglob("*.py"))


def test_every_setting_the_code_reads_is_in_the_readme():
    names = set(re.findall(r'getenv\(\s*"([A-Z_]+)"', CODE))
    assert names, "no settings found"
    missing = sorted(name for name in names if f"`{name}`" not in README)
    assert missing == []


def test_the_readme_names_only_routes_that_exist():
    import app as app_module

    routes = {rule.rule for rule in app_module.app.url_map.iter_rules()}
    named = set(re.findall(r"^### (?:GET|POST) `(/[a-z-]*)`", README, re.M))
    assert named and named <= routes
    assert {"/run-spot-query", "/validate-spot-query", "/get-pg-query", "/health"} <= named


def test_env_example_has_every_required_setting():
    example = (DOCS / "env.example").read_text(encoding="utf-8")
    keys = set(re.findall(r"^([A-Z_]+)=", example, re.M))
    listed = re.search(r"REQUIRED = \((.*?)\)", (API / "spot_api" / "query" / "main.py").read_text(encoding="utf-8"), re.S)
    required = set(re.findall(r'"([A-Z_]+)"', listed.group(1)))
    assert "TIMEOUT" in required and required <= keys


@pytest.mark.parametrize("phrase", ["**no authentication**", "SERVICE_AUTH"])
def test_auth_off_is_said(phrase):
    assert phrase in README


def test_the_quickstart_run_sets_every_required_setting():
    # the README's docker run left out TIMEOUT, so the container it starts exits at once
    listed = re.search(r"REQUIRED = \((.*?)\)", (API / "spot_api" / "query" / "main.py").read_text(encoding="utf-8"), re.S)
    required = set(re.findall(r'"([A-Z_]+)"', listed.group(1)))
    run = re.search(r"```bash\n(docker run .*?)```", README, re.S).group(1)
    assert required <= set(re.findall(r"-e ([A-Z_]+)=", run))


def test_the_readme_does_not_say_every_endpoint_needs_a_token():
    assert "All endpoints require a valid JWT" not in README
