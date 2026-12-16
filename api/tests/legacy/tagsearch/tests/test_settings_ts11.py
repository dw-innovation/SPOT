"""The service starts from its own docs.

`SEARCH_CONFIDENCE` was missing from `.env.example` (the start failed on `float(None)`), the docs
named the host `ELASTICSEARCH_URL` while the code read `SEARCH_ENGINE_HOST`, the README's model
gives 384 numbers where the index takes 768, and the README's port was not the container's.
"""

import re
from pathlib import Path

import pytest

from app.search_engine.settings import DEFAULTS, SettingsError, load_settings

API = Path(__file__).resolve().parents[4]
DOCS = API / "docs" / "tagsearch"   # the old service's README and .env.example
DATA = API / "data" / "tagsearch"


def test_nothing_set_gives_the_documented_defaults():
    settings = load_settings({})
    assert settings.search_engine_host == "http://localhost:9200"
    assert settings.manual_mapping == "manual_mapping_v5"
    assert settings.color_mapping == "color_mappings"
    assert settings.sent_transformer == "sentence-transformers/all-mpnet-base-v2"
    assert settings.port == 8080


def test_the_old_host_name_is_read_when_the_new_one_is_unset():
    assert load_settings({"ELASTICSEARCH_URL": "http://es:9200"}).search_engine_host == "http://es:9200"
    both = {"ELASTICSEARCH_URL": "http://old:9200", "SEARCH_ENGINE_HOST": "http://new:9200"}
    assert load_settings(both).search_engine_host == "http://new:9200"


def test_an_empty_value_is_unset():
    assert load_settings({"SEARCH_FUSION_WEIGHT": "  "}).search_fusion_weight == 0.2


@pytest.mark.parametrize("env,name", [
    ({"SEARCH_FUSION_WEIGHT": "high"}, "SEARCH_FUSION_WEIGHT"),
    ({"PORT": "80.5"}, "PORT"),
    ({"PORT": "0"}, "PORT"),
    ({"HEALTH_TIMEOUT_SECONDS": "-1"}, "HEALTH_TIMEOUT_SECONDS"),
])
def test_a_value_that_does_not_read_names_its_variable(env, name):
    with pytest.raises(SettingsError, match=name):
        load_settings(env)


def env_example():
    lines = (DOCS / "env.example").read_text().splitlines()
    return dict(line.split("=", 1) for line in lines if line and not line.startswith("#"))


def test_env_example_sets_every_setting_to_its_default():
    assert env_example() == DEFAULTS


def test_the_readme_lists_every_setting_with_its_default():
    readme = (DOCS / "README.md").read_text()
    rows = dict(re.findall(r"^\| `([A-Z_]+)` \| `([^`]*)` \|", readme, flags=re.M))
    assert rows == DEFAULTS


def test_the_container_listens_on_port():
    assert '--port "${PORT:-8080}"' in (API / "Dockerfile").read_text()


def test_the_default_model_fits_the_index():
    mappings = (DATA / "es_configs/manual_mapping/mappings.json").read_text()
    assert '"dims": 768' in mappings
    assert DEFAULTS["SENT_TRANSFORMER"].endswith("all-mpnet-base-v2")  # 768 numbers per text
