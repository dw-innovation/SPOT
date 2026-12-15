import json
import os
from argparse import ArgumentParser

import pandas as pd
from app.search_engine.index_meta import meta_for
from app.search_engine.reindex import document_id, rebuild
from app.search_engine.search_ops import lowercase_placeholders
from app.search_engine.utils import SETTINGS, load_model
from dotenv import load_dotenv
from elasticsearch import Elasticsearch
from elasticsearch import helpers
from loguru import logger
from tqdm import tqdm


def read_config(config_path: str) -> dict:
    """
    Load a JSON configuration file.

    Args:
        config_path (str): Path to the JSON config file.

    Returns:
        dict: Parsed JSON configuration as a dictionary.
    """
    with open(config_path) as f:
        config = json.load(f)
    return config


def manual_mapping_documents(rows, model):
    """(fixed id, document) per index file row; the id is the bundle id and the descriptor."""
    for row in rows:
        row = json.loads(row) if isinstance(row, str) else row
        name = row['key'].strip().lower()
        yield document_id(row['cluster_id'], name), {
            "name": name,
            "imr": lowercase_placeholders(row['imr']),
            "cluster_id": row['cluster_id'],
            "description": name,
            "embeddings": model.encode(name),
            "descriptors": row['descriptors'],
        }


def index_from_file(fpath: str, index_name: str, config: dict, keep: int = 2, clear_index: bool = False):
    """
    Fill a new version of the index `index_name` from a JSONL file and switch to it.

    Args:
        fpath (str): Path to the input JSONL file (one JSON object per line).
        index_name (str): The alias the service searches (MANUAL_MAPPING), e.g. manual_mapping_v5.
        config (dict): Configuration dictionary with keys:
                       - 'settings': Path to index settings JSON file.
                       - 'mappings': Path to index mappings JSON file.
        keep (int): Versions to keep, the new one included (2: the one before stays to roll back).
        clear_index (bool): Ignored. Every run fills a new index, so there is nothing to clear;
                       deleting the live index first took the search down for minutes.

    Behavior:
        - Creates `<index_name>-<UTC time>` with the given settings and mappings, the mappings'
          `_meta` naming the model and a probe vector.
        - Encodes each descriptor with the model and sends the documents in batches, each with a
          fixed id; a failed document or a wrong count stops the run and deletes the new index.
        - Points the alias `index_name` at the new index in one atomic step, then deletes the
          versions beyond `keep`.
    """
    if clear_index:
        logger.info("--clear_index is not needed any more: each run fills a new index")
    es = Elasticsearch(
        SETTINGS.search_engine_host,  # Elasticsearch endpoint
        request_timeout = 120,
        **({"basic_auth": SETTINGS.basic_auth} if SETTINGS.basic_auth else {}),
    )

    settings = read_config(config["settings"])
    mappings = read_config(config["mappings"])

    logger.info(f"Loading data at {fpath}")
    with open(fpath, 'r') as json_file:
        data = list(json_file)
    logger.info(f"Data loaded. It has {len(data)} entries.")

    model = load_model()
    logger.info(f"ML model is loaded.")

    # The model goes with the index (index_meta.py)
    mappings = {**mappings, "_meta": meta_for(model, SETTINGS.sent_transformer)}
    documents = manual_mapping_documents(tqdm(data, total=len(data)), model)
    result = rebuild(es, index_name, documents, settings=settings, mappings=mappings, keep=keep)
    logger.info(f"{result['count']} tags indexed in {result['index']}, now searched as {index_name}.")
    return result


if __name__ == '__main__':
    # CLI argument parser for running the script
    parser = ArgumentParser()
    parser.add_argument("--index_manual_mappings", action="store_true")
    parser.add_argument("--index_name", type=str)
    parser.add_argument("--clear_index", action="store_true", help="ignored: each run fills a new index")
    parser.add_argument("--keep", type=int, default=2, help="versions to keep, the new one included")
    parser.add_argument("--config_settings", type=str)
    parser.add_argument("--config_mappings", type=str)
    parser.add_argument("--fpath", type=str)

    args = parser.parse_args()

    if args.index_manual_mappings:
        index_from_file(fpath=args.fpath,
                        index_name=args.index_name or SETTINGS.manual_mapping,
                        keep=args.keep,
                        clear_index=args.clear_index,
                        config={"settings": args.config_settings,
                                "mappings": args.config_mappings})
