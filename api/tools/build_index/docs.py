"""The docarray document of the first index (`embed.py`). docarray is needed here and nowhere else."""

import os

from docarray import BaseDoc
from docarray.index.backends.elastic import ElasticDocIndex
from docarray.typing import NdArray


class OSMTag(BaseDoc):
    text: str
    osm_tag: str
    uri: str
    name: str
    name_embedding: NdArray[384]
    description_embedding: NdArray[384]


def connect_search_engine():
    return ElasticDocIndex[OSMTag](hosts=os.getenv("SEARCH_ENGINE_HOST"),
                                   index_name=os.getenv("SEARCH_ENGINE_INDEX"))
