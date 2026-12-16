import asyncio
import time

from spot_api.common.health import HealthRegistry


def run(registry, timeout=1.0):
    return asyncio.run(registry.report(timeout))


def test_no_module_is_healthy():
    report, healthy = run(HealthRegistry())
    assert healthy and report["status"] == "ok" and report["modules"] == {}


def test_it_adds_up_the_modules():
    h = HealthRegistry()
    h.add("tagsearch", "elasticsearch", lambda: "answers")

    async def hub():
        return "reachable"

    h.add("nlp", "llm hub", hub)
    h.add_module("query")
    report, healthy = run(h)
    assert healthy and report["status"] == "ok"
    assert set(report["modules"]) == {"tagsearch", "nlp", "query"}
    check = report["modules"]["nlp"]["checks"]["llm hub"]
    assert check["ok"] and check["detail"] == "reachable" and check["critical"] and "latencyMs" in check
    assert report["modules"]["query"] == {"status": "ok", "checks": {}}


def test_a_failed_critical_check_is_degraded_and_a_failed_other_one_a_warning():
    h = HealthRegistry()

    def boom():
        raise RuntimeError("down")

    h.add("tagsearch", "elasticsearch", boom)
    h.add("nlp", "mongodb", boom, critical=False)
    report, healthy = run(h)
    assert not healthy and report["status"] == "degraded"
    assert report["modules"]["tagsearch"]["status"] == "degraded"
    assert report["modules"]["nlp"]["status"] == "ok"
    assert report["warnings"] == ["nlp.mongodb"]
    assert report["modules"]["tagsearch"]["checks"]["elasticsearch"]["detail"] == "RuntimeError: down"


def test_a_check_that_hangs_is_bounded_and_the_others_run_at_the_same_time():
    h = HealthRegistry()
    h.add("a", "slow", lambda: time.sleep(1))

    async def hangs():
        await asyncio.sleep(1)

    h.add("a", "async slow", hangs)
    report, healthy = run(h, timeout=0.2)
    assert report["durationMs"] < 600 and not healthy  # not 1000 + 1000: both waited at the same time, for 0.2 s
    assert all("TimeoutError" in c["detail"] for c in report["modules"]["a"]["checks"].values())
