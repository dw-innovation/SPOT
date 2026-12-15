"""A generated cluster has at least two objects.

The training data generator drew minPoints from 1 to 20, so some training queries asked for
"clusters" of a single object, which the IMR treats as every object on its own. Now 2 to 20.
"""

from types import SimpleNamespace

import numpy as np

from datageneration.data_model import Entity
from datageneration.generate_combination_table import QueryCombinationGenerator


def test_every_generated_cluster_has_at_least_two_points():
    np.random.seed(31)
    generator = SimpleNamespace(prob_of_cluster_entities=1.0)
    entities = [Entity(id=i, is_area=False, name=f"thing {i}") for i in range(400)]
    clusters = QueryCombinationGenerator.add_cluster_entities(generator, entities)
    counts = [entity.minPoints for entity in clusters]
    assert all(entity.type == "cluster" for entity in clusters)
    assert min(counts) == 2 and max(counts) == 20
