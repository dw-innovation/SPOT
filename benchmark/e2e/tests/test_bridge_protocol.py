"""The Node bridge's line protocol with an invented process in place of Node: a late answer to a
request that timed out must not shift the answers of later requests."""

import selectors
import subprocess
import sys

import pytest

from e2e.frontend import BridgeError, FrontendBridge

FAKE = r"""
import json, sys, time
for line in sys.stdin:
    message = json.loads(line)
    if message["id"] == 1:
        time.sleep(0.6)
    print(json.dumps({"id": message["id"], "ok": True, "result": message["op"]}), flush=True)
"""


class Settings:
    hop_timeout = 0.3


@pytest.fixture
def bridge():
    running = FrontendBridge(Settings())
    running.process = subprocess.Popen([sys.executable, "-I", "-c", FAKE], stdin=subprocess.PIPE,
                                       stdout=subprocess.PIPE)
    running._selector = selectors.DefaultSelector()
    running._selector.register(running.process.stdout, selectors.EVENT_READ)
    running.timeout = 2.0
    yield running
    running.close()


def test_late_answer_of_a_timed_out_request_is_dropped(bridge):
    bridge.timeout = 0.3
    with pytest.raises(BridgeError, match="no answer"):
        bridge.request("slow")
    bridge.timeout = 2.0
    answer, _ = bridge.request("next")
    assert answer["id"] == 2 and answer["result"] == "next"
    answer, _ = bridge.request("third")
    assert answer["id"] == 3 and answer["result"] == "third"
