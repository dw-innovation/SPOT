"""Fill the colour index from data/tagsearch/datasets/colour_bundles.csv (one document per colour descriptor).

    python -m build_index.index_colors [--csv data/tagsearch/datasets/colour_bundles.csv] [--keep 2]

Each run fills a new version of the index and switches the alias COLOR_MAPPING to it
(`reindex.rebuild`): running it again no longer appends a second copy of every colour.
"""

from argparse import ArgumentParser

import pandas as pd
from dotenv import load_dotenv
from elasticsearch import Elasticsearch
from loguru import logger

from spot_api.tagsearch.settings import load_settings

from .reindex import document_id, rebuild

load_dotenv()

# Keyword type for exact matches of the descriptor
COLOUR_MAPPINGS = {"properties": {"name": {"type": "keyword"}}}


def colour_documents(color_bundles):
    """(fixed id, document) per colour descriptor of each row of the colour sheet.

    A descriptor written twice in one row ("dark red", "apricot") is one document: the copy was
    the same document twice.
    """
    seen = set()
    for color_bundle in color_bundles:
        color_values = [value.strip() for value in color_bundle['Colour Values'].split(',')]
        for color_descriptor in (d.strip() for d in color_bundle['Colour Descriptors'].split(',')):
            # Id from descriptor and values: the same descriptor with other values is kept.
            doc_id = document_id(color_descriptor, *color_values)
            if doc_id in seen:
                continue
            seen.add(doc_id)
            yield doc_id, {"name": color_descriptor, "color_values": color_values}


def index_colours(es, index_name: str, csv_path: str = 'data/tagsearch/datasets/colour_bundles.csv', keep: int = 2) -> dict:
    color_bundles = pd.read_csv(csv_path).to_dict(orient='records')
    result = rebuild(es, index_name, colour_documents(color_bundles), mappings=COLOUR_MAPPINGS, keep=keep)
    logger.info(f"{result['count']} colours indexed in {result['index']}, now searched as {index_name}.")
    return result


if __name__ == '__main__':
    parser = ArgumentParser()
    parser.add_argument("--csv", default='data/tagsearch/datasets/colour_bundles.csv')
    parser.add_argument("--keep", type=int, default=2, help="versions to keep, the new one included")
    args = parser.parse_args()

    settings = load_settings()
    es = Elasticsearch(settings.search_engine_host, request_timeout=120,
                       **({"basic_auth": settings.basic_auth} if settings.basic_auth else {}))  # Elasticsearch endpoint
    index_colours(es, settings.color_mapping, args.csv, keep=args.keep)
