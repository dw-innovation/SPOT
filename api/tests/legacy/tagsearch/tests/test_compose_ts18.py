"""The compose of the deployment (docker-compose.yml at the root) gives Elasticsearch 1 GB of heap and keeps its disk watermarks."""

from pathlib import Path

COMPOSE = (Path(__file__).resolve().parents[5] / "docker-compose.yml").read_text()


def test_one_gigabyte_of_heap():
    assert "ES_JAVA_OPTS=-Xms${SPOT_ES_HEAP:-1g} -Xmx${SPOT_ES_HEAP:-1g}" in COMPOSE


def test_the_disk_watermarks_stay_on():
    assert "threshold_enabled=false" not in COMPOSE


def test_security_on_and_the_port_on_loopback_only():
    assert "xpack.security.enabled=true" in COMPOSE
    assert "xpack.security.enabled=false" not in COMPOSE
    assert '"127.0.0.1:9200:9200"' in COMPOSE
