"""The logging decision of 27 Nov 2026: a record keeps what the user typed only when the
frontend says the user agreed (X-Spot-Log-Consent: yes); no header means no. The model and
MongoDB are replaced, as in test_endpoint_errors.py."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_endpoint_errors import service  # noqa: E402,F401  (the fixture)

APP = Path(__file__).resolve().parents[1] / "app"
sys.path.insert(0, str(APP))
import log_consent  # noqa: E402

TEXT = ("inputSentence", "imr", "display", "rawOutput", "warnings", "error")


def test_the_header_and_the_setting():
    assert log_consent.consent_of({"x-spot-log-consent": "yes"}) is True
    assert log_consent.consent_of({"x-spot-log-consent": " YES "}) is True
    assert log_consent.consent_of({"x-spot-log-consent": "no"}) is False
    assert log_consent.consent_of({}) is False and log_consent.consent_of(None) is False
    assert log_consent.stores_text(True, {}) and not log_consent.stores_text(False, {})
    assert not log_consent.stores_text(True, {"NLP_RECORD_TEXT": "never"})
    assert log_consent.stores_text(False, {"NLP_RECORD_TEXT": "always"})


@pytest.mark.parametrize("headers", [{}, {"X-Spot-Log-Consent": "no"}, {"X-Spot-Log-Consent": "maybe"}])
def test_without_the_agreement_a_success_is_recorded_without_text(service, headers):
    call, *_ = service
    response, sent, logged = call(headers=headers)
    assert response.status_code == 200
    assert response.json()["inputSentence"] == "Cafes in Bonn"  # the answer is unchanged
    record = logged[-1]
    assert record["consent"] is False and record["status"] == "success"
    assert record["sentenceChars"] == len("Cafes in Bonn")
    assert record["username"] == "test" and record["modelId"] == "invented-model"
    for field in TEXT:
        assert field not in record
    assert "Bonn" not in repr(record) and "cafe" not in repr(record)


def test_with_the_agreement_everything_is_recorded(service):
    call, *_ = service
    response, sent, logged = call(headers={"X-Spot-Log-Consent": "yes"})
    record = logged[-1]
    assert record["consent"] is True
    assert record["inputSentence"] == "Cafes in Bonn" and record["rawOutput"]
    assert record["imr"]["nodes"][0]["name"] == "cafe"


def test_the_record_carries_the_wordings_version_with_the_agreement(service):
    # The version goes in every record: only with "yes", and only
    # when it looks like a version.
    call, *_ = service
    _, _, logged = call(headers={"X-Spot-Log-Consent": "yes", "X-Spot-Log-Consent-Version": "draft-2026-11-27"})
    assert logged[-1]["consentVersion"] == "draft-2026-11-27"
    _, _, logged = call(headers={"X-Spot-Log-Consent": "no", "X-Spot-Log-Consent-Version": "draft-2026-11-27"})
    assert logged[-1]["consentVersion"] is None
    _, _, logged = call(headers={"X-Spot-Log-Consent": "yes", "X-Spot-Log-Consent-Version": "<b>odd</b>"})
    assert logged[-1]["consentVersion"] is None


def test_failures_and_unknown_models_keep_no_text_without_it(service):
    call, *_ = service
    _, _, logged = call(answer="I cannot help with Bonn.", headers={})
    failure = logged[-1]
    assert failure["status"] == "error" and failure["errorType"] == "modelOutputInvalid"
    assert failure["consent"] is False and "rawOutput" not in failure and "error" not in failure
    _, _, logged = call(model="t5", headers={})
    unknown = logged[-1]
    assert unknown["errorType"] == "unknownModel" and "inputSentence" not in unknown


def test_the_debug_log_has_the_model_answer_only_with_the_agreement(service):
    call, main, *_ = service
    from loguru import logger
    lines = []
    sink = logger.add(lambda message: lines.append(str(message)), level="DEBUG")
    try:
        call(headers={})
        assert not any("Raw LLMHub response" in line for line in lines)
        assert not any("Bonn" in line for line in lines)
        call(headers={"X-Spot-Log-Consent": "yes"})
        assert any("Raw LLMHub response" in line for line in lines)
    finally:
        logger.remove(sink)


def test_always_is_for_the_local_stack(service, monkeypatch):
    call, *_ = service
    monkeypatch.setenv("NLP_RECORD_TEXT", "always")
    _, _, logged = call(headers={})
    assert logged[-1]["inputSentence"] == "Cafes in Bonn" and logged[-1]["consent"] is False
