"""validate_spot_query checks each thing before it reads it.

It looped over the nodes before checking that there were any, and built an edge's (min, max)
pair before checking that the edge had both ends, so a malformed query was a TypeError (a 500)
instead of a ValueError with a code. The routes run the schema first, which catches most of
this; the function is also called on its own (the NLP and the tests), so it must hold alone.
"""

import pytest

from lib.utils import validate_spot_query
from tests.conftest import CAFE, PHARMACY


@pytest.mark.parametrize("spot_query, code", [
    ({}, "missingNodes"),
    ({"nodes": None}, "missingNodes"),
    ({"nodes": "cafe"}, "missingNodes"),
    (None, "missingNodes"),
    ({"nodes": [{"name": "cafe", "filters": CAFE["filters"]}]}, "missingNodeIdOrName"),
    ({"nodes": [{"id": 0, "filters": CAFE["filters"]}]}, "missingNodeIdOrName"),
    ({"nodes": [CAFE, PHARMACY], "edges": [{"source": 0, "type": "distance", "value": "1 m"}]},
     "missingEdgeSourceOrTarget"),
    ({"nodes": [CAFE, PHARMACY], "edges": [{"source": 0, "target": None, "type": "contains"}]},
     "missingEdgeSourceOrTarget"),
    ({"nodes": [CAFE, PHARMACY], "edges": [{"source": 0, "target": 7, "type": "contains"}]},
     "edgeSourceOrTargetNotInNodes"),
    ({"nodes": [CAFE, PHARMACY], "edges": [{"source": 1, "target": 1, "type": "contains"}]},
     "selfReferencingEdge"),
    ({"nodes": [CAFE, PHARMACY], "edges": [{"source": 0, "target": 1, "type": "contains"},
                                           {"source": 1, "target": 0, "type": "contains"}]},
     "duplicateOrInvertedEdge"),
    ({"nodes": [CAFE, {**PHARMACY, "name": "cafe"}]}, "duplicateNodeNames"),
    ({"nodes": [CAFE, {**PHARMACY, "id": 0}]}, "duplicateNodeIds"),
    ({"nodes": [{**CAFE, "filters": []}]}, "missingFilterInNode"),
])
def test_malformed_queries_are_value_errors_with_a_code(spot_query, code):
    with pytest.raises(ValueError) as caught:
        validate_spot_query(spot_query)
    assert str(caught.value) == code


def test_a_query_without_nodes_or_edges_is_fine_here():
    # the draft with nothing to search; running it is refused by the schema's run form
    validate_spot_query({"nodes": []})
    validate_spot_query({"nodes": [CAFE, PHARMACY], "edges": None})
