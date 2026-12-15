import os
from tqdm import tqdm
from sentence_transformers import SentenceTransformer
from docarray.typing import NdArray
from docarray import BaseDoc
from docarray.index.backends.elastic import ElasticDocIndex
from pydantic import Field
from dotenv import load_dotenv
from elasticsearch import Elasticsearch

try:
    from search_engine.settings import load_settings
except ImportError:  # imported as app.search_engine.utils (the index scripts, the tests)
    from app.search_engine.settings import load_settings

load_dotenv()

SETTINGS = load_settings()
MANUAL_MAPPING = SETTINGS.manual_mapping
COLOR_MAPPING = SETTINGS.color_mapping

class OSMTag(BaseDoc):
    text: str
    osm_tag: str
    uri: str
    name: str
    name_embedding: NdArray[384]
    description_embedding: NdArray[384]


def load_model():
    return SentenceTransformer(SETTINGS.sent_transformer)


def connect_search_engine():
    return ElasticDocIndex[OSMTag](hosts=os.getenv("SEARCH_ENGINE_HOST"),
                                   index_name=os.getenv("SEARCH_ENGINE_INDEX"))


def search_engine_client(**options):
    """The Elasticsearch client; signs in with SEARCH_ENGINE_PASSWORD when it is set."""
    if SETTINGS.basic_auth:
        options["basic_auth"] = SETTINGS.basic_auth
    return Elasticsearch(SETTINGS.search_engine_host, **options)


def encode(text: str, model):
    embedding = model.encode(text)
    return embedding
