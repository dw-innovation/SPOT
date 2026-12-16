"""The data files are in api/data, the modules find them there, and the image copies each of them."""
import re
from pathlib import Path

import pytest

from spot_api.chat import assets as chat_assets
from spot_api.nlp import assets as nlp_assets
from spot_api.query import assets as query_assets
from spot_api.tagsearch import bundle_sheet

API = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def no_overrides(monkeypatch):
    for name in ("SPOT_CHAT_ASSETS", "SPOT_NLP_ASSETS", "SPOT_QUERY_ASSETS", "SPOT_TAGSEARCH_DATA"):
        monkeypatch.delenv(name, raising=False)


def test_the_modules_find_their_files_in_the_data_folder():
    assert query_assets.assets_dir() == API / "data" / "query"
    assert (query_assets.assets_dir() / "schemas" / "imr.v2.json").is_file()
    assert (query_assets.assets_dir() / "sql" / "opening_hours.sql").is_file()
    assert nlp_assets.schema_file() == API / "data" / "nlp" / "schemas" / "imr.v2.json" and nlp_assets.schema_file().is_file()
    assert nlp_assets.prompt_file() == API / "data" / "nlp" / "data" / "prompt.txt"
    assert chat_assets.data_dir() == API / "data" / "chat" / "data"
    assert (chat_assets.data_dir() / "SPOT_OSM-tag-bundles.csv").is_file() and (chat_assets.data_dir() / "spot_colours.csv").is_file()
    assert bundle_sheet.SHEET == API / "data" / "tagsearch" / "datasets" / "SPOT_OSM-tag-bundles.csv" and bundle_sheet.SHEET.is_file()
    assert bundle_sheet.INDEX_FILE.is_file()


def test_a_named_folder_replaces_the_default(monkeypatch, tmp_path):
    monkeypatch.setenv("SPOT_QUERY_ASSETS", str(tmp_path))
    monkeypatch.setenv("SPOT_NLP_ASSETS", str(tmp_path))
    monkeypatch.setenv("SPOT_CHAT_ASSETS", str(tmp_path))
    assert query_assets.assets_dir() == tmp_path
    assert nlp_assets.schema_file() == tmp_path / "schemas" / "imr.v2.json"
    assert chat_assets.data_dir() == tmp_path / "data"
    monkeypatch.setenv("SPOT_CHAT_ENV_FILE", str(tmp_path / "x.env"))
    assert chat_assets.env_file() == tmp_path / "x.env"


def test_the_image_copies_files_that_are_there_and_the_build_context_keeps_them():
    dockerfile = (API / "Dockerfile").read_text(encoding="utf-8")
    ignored = {line.strip().rstrip("/") for line in (API / ".dockerignore").read_text().splitlines() if line.strip()}
    copies = re.findall(r"^COPY (?:--\S+ )*(.+) \S+$", dockerfile, re.M)
    assert len(copies) >= 6
    for line in copies:
        for source in line.split():
            assert (API / source).exists(), source
            assert source.split("/")[0] not in ignored, f"{source} is in .dockerignore"
    # the settings that name the copies in the image
    for name in ("SPOT_QUERY_ASSETS", "SPOT_NLP_ASSETS", "SPOT_CHAT_ASSETS", "BUNDLE_LIST"):
        assert f"ENV {name}=" in dockerfile
