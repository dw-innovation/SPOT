"""A part of an area, a compass direction, a size, counts, the nearest or biggest n, none within
and a minimum distance. The schema and option checks need no database; the `db_` tests run on the invented features
of `tests/pg_fixture.py` (cafes 101 west, 102 east, 103 north-centre; pharmacy 201 73 m east of cafe 101; benches
301-303 together and 304 alone; streets 711 (111 m) and 712 (143 m); park 501 about 3 ha; playground way 603).
"""

import copy

import pytest

from lib import finer_terms, imr_schema
from lib.errors import SpotQueryError
from lib.utils import clean_spot_query, unwrap_area_feature, validate_spot_query
from tests.conftest import CAFE
from tests.pg_fixture import BOX
from tests.test_db_queries import BBOX, PHARMACY, found, leaf, node, run

BENCH = node(2, "bench", leaf("amenity", "bench"))
SQUARE = {"type": "Polygon", "coordinates": [[[BOX[0], BOX[1]], [BOX[2], BOX[1]], [BOX[2], BOX[3]],
                                              [BOX[0], BOX[3]], [BOX[0], BOX[1]]]]}


def test_the_schema_takes_the_new_fields():
    doc = {"area": {"type": "area", "value": "x", "geometry": SQUARE, "part": "north"},
           "nodes": [dict(copy.deepcopy(CAFE), size={"min_area": "1 ha"}, top={"n": 3, "by": "area"}),
                     dict(copy.deepcopy(CAFE), id=1, name="b")],
           "edges": [{"source": 0, "target": 1, "type": "distance", "value": "100 m", "direction": "east",
                      "min_value": "20 m", "min_count": 2}]}
    imr_schema.check_resolved(doc)


def test_the_schema_refuses_an_unknown_direction():
    from jsonschema.exceptions import ValidationError
    doc = {"area": BBOX, "nodes": [copy.deepcopy(CAFE), dict(copy.deepcopy(CAFE), id=1, name="b")],
           "edges": [{"source": 0, "target": 1, "type": "distance", "value": "1 m", "direction": "up"}]}
    with pytest.raises(ValidationError):
        imr_schema.check_resolved(doc)


def test_an_edge_with_options_keeps_its_direction():
    query = {"nodes": [CAFE, PHARMACY], "edges": [
        {"source": 1, "target": 0, "type": "distance", "value": "50 m", "direction": "east"}]}
    edge = clean_spot_query(query)["edges"][0]
    assert (edge["source"], edge["target"]) == (1, 0)


@pytest.mark.parametrize("edge", [
    {"direction": "east", "negate": True},
    {"negate": True, "min_count": 2},
    {"min_count": 3, "max_count": 2},
    {"min_count": -1},
    {"min_count": True},
])
def test_options_that_contradict_are_refused(edge):
    query = {"nodes": [CAFE, PHARMACY], "edges": [dict(source=0, target=1, type="distance", value="1 m", **edge)]}
    with pytest.raises(SpotQueryError) as error:
        validate_spot_query(query)
    assert str(error.value).startswith("invalidEdge")


def test_a_direction_on_a_contains_edge_is_refused():
    query = {"nodes": [CAFE, PHARMACY], "edges": [dict(source=0, target=1, type="contains", direction="east")]}
    with pytest.raises(SpotQueryError):
        validate_spot_query(query)


@pytest.mark.parametrize("top", [{"n": 0, "by": "area"}, {"n": 3, "by": "colour"}, {"n": 3, "by": "distance"},
                                 {"n": 3, "by": "distance", "to": 9}, {"n": 500, "by": "area"}])
def test_a_top_that_cannot_be_read_is_refused(top):
    query = {"nodes": [dict(CAFE, top=top), PHARMACY]}
    with pytest.raises(SpotQueryError) as error:
        validate_spot_query(query)
    assert str(error.value).startswith("invalidTop")


def test_sizes_are_read_with_their_units():
    assert finer_terms.area_metres("1 ha") == 10000
    assert finer_terms.area_metres("2 km2") == 2_000_000
    assert finer_terms.area_metres(500) == 500
    with pytest.raises(SpotQueryError):
        finer_terms.area_metres("big")
    with pytest.raises(SpotQueryError):
        finer_terms.area_metres("3 parsecs")


def test_a_part_of_an_area_is_cut_before_the_search():
    area = {"type": "area", "value": "x", "geometry": SQUARE, "part": "west"}
    out = unwrap_area_feature({"area": area})["area"]
    assert "part" not in out
    lons = [c[0] for c in out["geometry"]["coordinates"][0]]
    assert max(lons) == pytest.approx((BOX[0] + BOX[2]) / 2) and min(lons) == BOX[0]


def test_the_middle_third_and_a_quarter():
    middle = finer_terms.cut_area_part(SQUARE, "center")["coordinates"][0]
    assert min(c[0] for c in middle) == pytest.approx(BOX[0] + (BOX[2] - BOX[0]) / 3)
    quarter = finer_terms.cut_area_part(SQUARE, "northeast")["coordinates"][0]
    assert min(c[0] for c in quarter) == pytest.approx((BOX[0] + BOX[2]) / 2)
    assert min(c[1] for c in quarter) == pytest.approx((BOX[1] + BOX[3]) / 2)


def test_a_part_that_is_none_of_them_is_a_400_reason():
    area = {"type": "area", "value": "x", "geometry": SQUARE, "part": "up"}
    with pytest.raises(SpotQueryError) as error:
        validate_spot_query({"area": area, "nodes": [CAFE]})
    assert str(error.value).startswith("invalidAreaPart")


def area_of(part):
    return {"type": "area", "value": "square", "geometry": SQUARE, "part": part}


def test_db_the_west_and_the_east_of_an_area(db_client):
    assert found(run(db_client, [CAFE], area=area_of("west"))) == {"cafe": {"node/101"}}
    assert found(run(db_client, [CAFE], area=area_of("east"))) == {"cafe": {"node/102", "node/103"}}
    assert found(run(db_client, [BENCH], area=area_of("north")))["bench"] == {"node/304"}
    assert found(run(db_client, [BENCH], area=area_of("south")))["bench"] == {"node/301", "node/302", "node/303"}


def test_db_a_direction_within_45_degrees(db_client):
    # the pharmacy lies 73 m east of cafe 101
    def edge(direction, source=1, target=0):
        return [{"source": source, "target": target, "type": "distance", "value": "200 m", "direction": direction}]
    assert found(run(db_client, [CAFE, PHARMACY], edge("east"))) == {"cafe": {"node/101"}, "pharmacy": {"node/201"}}
    assert found(run(db_client, [CAFE, PHARMACY], edge("southwest"))) == {}
    assert found(run(db_client, [CAFE, PHARMACY], edge("north"))) == {}
    assert found(run(db_client, [CAFE, PHARMACY], edge("west"))) == {}
    # seen the other way round: the cafe lies west of the pharmacy
    assert found(run(db_client, [CAFE, PHARMACY], edge("west", source=0, target=1)))["cafe"] == {"node/101"}


def test_db_none_within_a_distance(db_client):
    edges = [{"source": 0, "target": 1, "type": "distance", "value": "500 m", "negate": True}]
    # cafes 101 and 103 have the pharmacy within 500 m (73 m, about 465 m), 102 has not (about 645 m)
    assert found(run(db_client, [CAFE, PHARMACY], edges)) == {"cafe": {"node/102"}}


def test_db_none_within_works_the_other_way_round_too(db_client):
    edges = [{"source": 1, "target": 0, "type": "distance", "value": "50 m", "negate": True}]
    assert found(run(db_client, [CAFE, PHARMACY], edges)) == {"pharmacy": {"node/201"}}


def test_db_at_least_so_many(db_client):
    edges = [{"source": 0, "target": 2, "type": "distance", "value": "600 m", "min_count": 3}]
    assert found(run(db_client, [CAFE, BENCH], edges)) == {
        "cafe": {"node/102"}, "bench": {"node/301", "node/302", "node/303", "node/304"}}
    edges[0]["min_count"] = 5
    assert found(run(db_client, [CAFE, BENCH], edges)) == {}


def test_db_at_most_so_many_includes_none(db_client):
    edges = [{"source": 0, "target": 2, "type": "distance", "value": "600 m", "max_count": 1}]
    assert found(run(db_client, [CAFE, BENCH], edges)) == {"cafe": {"node/101", "node/103"}}


def test_db_between_two_distances(db_client):
    # the pharmacy is 73 m from cafe 101 and about 465 m from cafe 103
    edges = [{"source": 0, "target": 1, "type": "distance", "value": "600 m", "min_value": "200 m"}]
    assert found(run(db_client, [CAFE, PHARMACY], edges)) == {"cafe": {"node/103"}, "pharmacy": {"node/201"}}   # 101 is too near, 102 too far


def test_db_a_size_of_its_own(db_client):
    park = node(0, "park", leaf("leisure", "park"), size={"min_area": "1 ha"})
    assert found(run(db_client, [park])) == {"park": {"way/501"}}
    park["size"] = {"min_area": "100 ha"}
    assert found(run(db_client, [park])) == {}
    playground = node(0, "playground", leaf("leisure", "playground"), size={"max_area": "5000 m2"})
    assert found(run(db_client, [playground])) == {"playground": {"way/603"}}   # the nodes have no area
    streets = node(0, "street", leaf("highway", "residential"), size={"min_length": "120 m"})
    assert found(run(db_client, [streets])) == {"street": {"way/712"}}


def test_db_the_longest_and_the_nearest(db_client):
    longest = node(0, "street", leaf("highway", "residential"), top={"n": 1, "by": "length"})
    assert found(run(db_client, [longest])) == {"street": {"way/712"}}
    shortest = node(0, "street", leaf("highway", "residential"), top={"n": 1, "by": "length", "order": "asc"})
    assert found(run(db_client, [shortest])) == {"street": {"way/711"}}
    nearest = dict(CAFE, top={"n": 1, "by": "distance", "to": 1})
    assert found(run(db_client, [nearest, PHARMACY])) == {"cafe": {"node/101"}, "pharmacy": {"node/201"}}
    two = dict(CAFE, top={"n": 2, "by": "distance", "to": 1})
    assert found(run(db_client, [two, PHARMACY]))["cafe"] == {"node/101", "node/103"}


def test_db_the_nearest_with_a_relation_keeps_the_relation(db_client):
    edges = [{"source": 0, "target": 1, "type": "distance", "value": "1 km"}]
    nearest = dict(CAFE, top={"n": 1, "by": "distance", "to": 1})
    assert found(run(db_client, [nearest, PHARMACY], edges))["cafe"] == {"node/101"}
