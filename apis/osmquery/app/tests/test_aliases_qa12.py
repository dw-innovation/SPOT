"""Node names are not SQL aliases.

The node name was the table alias of its CTE: a node named "__m" or "__row" clashed with the
aliases of the relation join, and PostgreSQL cuts identifiers at 63 bytes, so two long names
with the same first 63 bytes were one table (a 500, or the wrong rows). The aliases are now
n0, n1, ...; the names stay the set names of the result.
"""

import pytest

from lib.construct_relations import node_aliases
from tests.test_db_queries import found, leaf, node, run

LONG = "a cafe with a very long name that a chat model could well write out " * 2


def test_aliases_follow_the_nodes():
    assert node_aliases([{"id": 4}, {"id": 0}, {"id": 2}]) == {4: "n0", 0: "n1", 2: "n2"}


@pytest.mark.parametrize("cafe_name, pharmacy_name", [
    ("__m", "pharmacy"),
    ("__row", "__m"),
    ("n1", "n0"),
    (LONG + "one", LONG + "two"),
    ('cafe "quoted"', "pharmacy; DROP TABLE planet"),
])
def test_db_any_names_run(db_client, cafe_name, pharmacy_name):
    nodes = [node(0, cafe_name, leaf("amenity", "cafe")), node(1, pharmacy_name, leaf("amenity", "pharmacy"))]
    edges = [{"source": 0, "target": 1, "type": "distance", "value": "200 m"}]
    assert found(run(db_client, nodes, edges)) == {cafe_name: {"node/101"}, pharmacy_name: {"node/201"}}
