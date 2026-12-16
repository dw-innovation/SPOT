"""A budget that runs out during the
conversion is a 504, not a 500 `conversionFailed`; a hub 4xx is not retried; MAX_RETRIES=0 and the
other number settings are refused at start. The model and MongoDB are replaced (as in
test_fail_fast_23.py)."""

import asyncio
import importlib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_fail_fast_23 import GOOD, service  # noqa: E402,F401  (the fixture)

APP = Path(__file__).resolve().parents[1] / "app"


class HubError(Exception):
    def __init__(self, status_code):
        super().__init__(f"hub answered {status_code}")
        self.status_code = status_code


def test_a_budget_that_runs_out_in_the_conversion_is_a_504_not_a_500(service):
    call, main, adopt, llmhub, mp, asked, sleeps, logged = service
    mp.setattr(main, "REQUEST_BUDGET_SECONDS", 0.3)

    async def slow(parsed):
        await asyncio.Event().wait()

    mp.setattr(main.MODEL_INFERENCES["llmhub"], "adopt", slow)
    response = call()
    assert response.status_code == 504 and response.json()["errorType"] == "conversionTimeout"
    assert len(asked) == 1 and sleeps == []


@pytest.mark.parametrize("code", [400, 401, 403, 404, 422])
def test_a_hub_4xx_is_not_retried(service, code):
    call, main, adopt, llmhub, mp, asked, sleeps, logged = service
    response = call(answers=(HubError(code),))
    assert response.status_code == 503 and response.json()["errorType"] == "modelUnavailable"
    assert len(asked) == 1 and sleeps == []


@pytest.mark.parametrize("code", [408, 429, 500, 502, 503])
def test_a_hub_that_may_recover_is_still_retried(service, code):
    call, main, adopt, llmhub, mp, asked, sleeps, logged = service
    response = call(answers=(HubError(code), GOOD))
    assert response.status_code == 200 and len(asked) == 2


@pytest.mark.parametrize("name,value", [("MAX_RETRIES", "0"), ("MAX_RETRIES", "-1"), ("MAX_RETRIES", "two"),
                                        ("MAX_RETRIES", "1.5"), ("REQUEST_BUDGET_SECONDS", "0"),
                                        ("REQUEST_BUDGET_SECONDS", "-5"), ("REQUEST_BUDGET_SECONDS", "soon"),
                                        ("REQUEST_BUDGET_SECONDS", "nan")])
def test_a_junk_number_setting_stops_the_start(monkeypatch, tmp_path, name, value):
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("invented prompt")
    for key, val in {"PROMPT_FILE": str(prompt), "LLMHUB_MODEL": "m", "LLMHUB_ENDPOINT": "http://127.0.0.1:9/v1",
                     "LLMHUB_KEY": "k", "MONGO_URI": "mongodb://127.0.0.1:9/?serverSelectionTimeoutMS=100",
                     "MONGO_DB_NAME": "invented", "MONGO_COLLECTION_NAME": "invented", "LOG_FILE": "", name: value}.items():
        monkeypatch.setenv(key, val)
    monkeypatch.syspath_prepend(str(APP))
    for module in ("main", "llmhub_inference", "imr_check", "adopt_generation"):
        sys.modules.pop(module, None)
    with pytest.raises(ValueError, match=name):
        importlib.import_module("main")
    for module in ("main", "llmhub_inference", "imr_check", "adopt_generation"):
        sys.modules.pop(module, None)
