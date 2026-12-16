"""Image lab: research prototype that turns photos into SPOT queries (the chat's photo search,
`spot_api.chat.images`, imports its scene call, mapping and query builder when SPOT_IMAGE_UPLOAD=on).

Modules:
- `commons`: builds the test set from openly licensed, geotagged Wikimedia Commons photos.
- `osm_check`: counts OSM objects of SPOT descriptors around a point (Overpass, cached), so each
  test location is known to be checkable.
- `score`: the one score every image run is judged by (object recall / precision / F1 against the
  hand list, query validity, hit at the true location).
"""
