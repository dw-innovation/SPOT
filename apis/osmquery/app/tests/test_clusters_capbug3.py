"""A cluster is one group of close objects, whatever tags its members have.

The cluster CTE grouped DBSCAN's rows by cluster, tags and primitive type, so three picnic
tables of which two carry an extra tag came out as three "clusters" of one, below minPoints;
and the members came in no fixed order (the benchmark saw the same 49 ids in other groups,
`g056`). Now one row per cluster, its members sorted, and the tags all members share.
"""

from tests.test_db_queries import leaf, node, run


def tables(**extra):
    settings = {"minPoints": 3, "maxDistance": "20 m", **extra}
    return [node(0, "picnic table", leaf("leisure", "picnic_table"), kind="cluster", **settings)]


def features(answer):
    assert answer.status_code == 200, answer.get_json()
    return answer.get_json()["results"]["features"]


def test_db_members_with_different_tags_form_one_cluster(db_client):
    [cluster] = features(run(db_client, tables()))
    props = cluster["properties"]
    assert props["osm_ids"] == ["node/911", "node/912", "node/913"]
    # only what all three share
    assert props["tags"] == {"leisure": "picnic_table"}
    assert props["primitive_type"] == "node"
    assert cluster["geometry"]["type"] == "Point"


def test_db_the_same_query_gives_the_same_clusters(db_client):
    benches = [node(0, "bench", leaf("amenity", "bench"), kind="cluster", minPoints=2, maxDistance="50 m")]
    first = [f["properties"]["osm_ids"] for f in features(run(db_client, benches))]
    for _ in range(3):
        assert [f["properties"]["osm_ids"] for f in features(run(db_client, benches))] == first
    assert first == [["node/301", "node/302", "node/303"]]


def test_db_a_cluster_of_mixed_types(db_client):
    # cafes 101-103 (nodes) and the park (a way) within 1 km of each other
    mixed = [{"id": 0, "type": "cluster", "name": "place", "minPoints": 4, "maxDistance": "1 km",
              "filters": [{"or": [leaf("amenity", "cafe"), leaf("leisure", "park")]}]}]
    [cluster] = features(run(db_client, mixed))
    props = cluster["properties"]
    assert set(props["osm_ids"]) >= {"node/101", "way/501"}
    assert props["primitive_type"] == "mixed"
    assert props["tags"] == {}
