"""A small key table written for the tests, so they need no sheet that is not in the repository.

`descriptors()` returns what `load_key_table` returns for a sheet with these rows: every
descriptor maps to its whole bundle, the first item being the bundle's canonical name. Set
`KEY_TABLE` to the path of a real bundle sheet (an .xlsx with a `descriptors` column) to run the
tests against it instead.
"""

import os

from benchmarking.utils import load_key_table

# One bundle per row, as in the sheet's `descriptors` column (separated by "|").
BUNDLES = [
    'color|colour|hue|shade|tint',
    'roof color|roof colour|roofing color',
    'roof material|roofing material|roofing',
    'building material|material|construction material|surface material|fabrication material',
    'levels|floors|storeys|stories|etage',
    'height',
    'cuisine|kitchen',
    'name|brand|brand name',
    'house number|building number',
    'religion',
    'outdoor seating|al fresco|outside seating area',
    'restaurant|eatery|diner',
    'cafe|coffee shop|coffeehouse',
    'bakery|bread shop',
    'pharmacy|drugstore|chemist',
    'bus stop|bus platform',
    'bus station|bus terminal',
    'car shop|car repair shop|car dealership',
    'aqueduct|water bridge',
    'social facility|social services',
    'petrol station|gas station|fuel station',
    'fabric shop|textile shop',
    'park|public garden|common',
    'soccer field|football pitch|soccer facility',
    'fountain|spring',
    'hut|shed|shack',
    'church|minster',
    'fire tower|lookout tower',
    'houseboat|floating home',
    'airport|air base|airfield',
    'military base|garrison',
    'building',
    'salt bin|grit bin|sand bin',
    'atm|cash machine',
    'mosque|masjid',
    'tower',
    'pergola|pavilion',
    'high-rise apartment|tall building',
    'charging station|charging base',
    'artwork|statue|sculpture',
    'music venue|concert venue',
    'library|public library',
    'clothing store|clothes shop',
    'shipdock|dock',
    'storage tank|silo',
    'bench|park bench',
]


def descriptors():
    path = os.environ.get('KEY_TABLE')
    if path:
        return load_key_table(path=path)
    table = {}
    for row in BUNDLES:
        bundle = list(dict.fromkeys(d.strip().lower() for d in row.split('|') if d.strip()))
        for descriptor in bundle:
            table[descriptor] = bundle
    return table
