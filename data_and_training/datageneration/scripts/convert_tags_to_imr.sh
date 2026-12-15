# Legacy: the tag search makes its index file itself (python -m app.search_engine.bundle_sheet in
# kid2-spot-osm-tag-search-api); the tag list is that repository's datasets/SPOT_OSM-tag-bundles.csv.
python -m datageneration.tags_to_imr \
--primary_key_table ../kid2-spot-osm-tag-search-api/datasets/SPOT_OSM-tag-bundles.csv \
--output_file datageneration/results/v17/imr-tag-search-indices.jsonl