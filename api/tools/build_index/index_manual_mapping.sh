# Fill the manual mapping index (run from api/, after `pip install -r tools/build_index/requirements.txt`).
echo indexing manual mappings

INDEX_NAME=manual_mapping_v5
MANUAL_MAPPINGS="data/tagsearch/datasets/imr-tag-search-indices.jsonl"
CONFIG_SETTINGS="data/tagsearch/es_configs/manual_mapping/settings.json"
CONFIG_MAPPINGS="data/tagsearch/es_configs/manual_mapping/mappings.json"

PYTHONPATH=.:tools python -m build_index.index \
--index_manual_mappings \
--index_name $INDEX_NAME \
--fpath $MANUAL_MAPPINGS \
--config_settings $CONFIG_SETTINGS \
--config_mappings $CONFIG_MAPPINGS
