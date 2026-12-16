"""Index building: the tools that fill the tag search's Elasticsearch indices. Not part of the service or its image.

    cd api && pip install -r tools/build_index/requirements.txt
    PYTHONPATH=.:tools python -m build_index.index --index_manual_mappings --fpath ... (see apis/osmtagsearch/scripts/index_manual_mapping.sh)
    PYTHONPATH=.:tools python -m build_index.index_colors

The service itself (`spot_api.tagsearch`) imports none of this: it runs without docarray, pandas or tqdm.
"""
