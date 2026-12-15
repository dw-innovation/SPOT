"""The gold builder without a database: IMR building, the reference SQL's parts, the split."""

import json
from pathlib import Path

import pytest

from e2e import gold

INDEX = {
    "cafe": [{"or": [{"key": "amenity", "operator": "=", "value": "cafe"}]}],
    "bench": [{"or": [{"key": "amenity", "operator": "=", "value": "bench"}]}],
    "park": [{"or": [{"key": "leisure", "operator": "=", "value": "park"}]}],
    "building": [{"or": [{"key": "building", "operator": "=", "value": "***any***"}]}],
    "cuisine": [{"or": [{"key": "cuisine", "operator": "=", "value": "***example***"}]}],
    "height": [{"or": [{"key": "height", "operator": "=", "value": "***numeric***"}]}],
    "name": [{"or": [{"key": "name", "operator": "~", "value": "***example***"},
                     {"key": "brand", "operator": "~", "value": "***example***"}]}],
    "roof color": [{"or": [{"key": "roof:colour", "operator": "=", "value": "***example***"},
                           {"key": "building:colour", "operator": "=", "value": "***example***"}]}],
    "outdoor seating": [{"or": [{"key": "outdoor_seating", "operator": "=", "value": "yes"}]}],
    "plain": [{"key": "shop", "operator": "=", "value": "bakery"}],
}
COLOURS = [(["red", "dark red"], ["red", "#ff0000"])]


def query(entities, relations=None, area="Bonn"):
    q = {"area": {"type": "area", "value": area}, "entities": entities}
    if relations:
        q["relations"] = relations
    return q


def test_to_metres_reads_the_clean_gold_forms():
    assert gold.to_metres("100 m") == 100
    assert gold.to_metres("1.5 km") == 1500
    assert gold.to_metres("500 ft") == pytest.approx(152.4)
    assert gold.to_metres("0.25 mi") == pytest.approx(402.336)
    assert gold.to_metres("250 yd") == pytest.approx(228.6)
    with pytest.raises(gold.GoldError):
        gold.to_metres("1,5 km")          # the gold is written clean; the sentence keeps the comma


def test_imr_uses_the_bundle_and_keeps_cluster_fields():
    imr = gold.gold_imr(query([{"id": 0, "type": "cluster", "name": "bench", "minPoints": 3,
                                "maxDistance": "20 m"}]), INDEX, COLOURS)
    node = imr["nodes"][0]
    assert node["filters"] == INDEX["bench"]
    assert (node["type"], node["minPoints"], node["maxDistance"]) == ("cluster", 3, "20 m")
    assert imr["area"] == {"type": "area", "value": "Bonn"} and imr["edges"] == []


def test_imr_wraps_a_bundle_without_logic_in_and():
    imr = gold.gold_imr(query([{"id": 0, "type": "nwr", "name": "plain"}]), INDEX, COLOURS)
    assert imr["nodes"][0]["filters"] == [{"and": INDEX["plain"]}]


def test_properties_are_anded_as_the_frontend_does():
    imr = gold.gold_imr(query([{"id": 0, "type": "nwr", "name": "cafe", "properties": [
        {"name": "cuisine", "operator": "=", "value": "italian"},
        {"name": "name", "operator": "~", "value": "Rösterei"},
        {"name": "roof color", "operator": "=", "value": "dark red"},
        {"name": "outdoor seating"}]}]), INDEX, COLOURS)
    block = imr["nodes"][0]["filters"][0]["and"]
    assert block[0] == INDEX["cafe"][0]
    assert block[1] == {"key": "cuisine", "operator": "=", "value": "italian"}
    assert block[2] == {"or": [{"key": "name", "operator": "~", "value": "Rösterei"},
                               {"key": "brand", "operator": "~", "value": "Rösterei"}]}
    assert {(f["key"], f["value"]) for f in block[3]["or"]} == {
        ("roof:colour", "red"), ("building:colour", "red"), ("roof:colour", "#ff0000"),
        ("building:colour", "#ff0000")}
    assert block[4] == {"or": [{"key": "outdoor_seating", "operator": "=", "value": "yes"}]}


def test_same_bundle_twice_gets_its_own_node_name():
    imr = gold.gold_imr(query([{"id": 0, "type": "nwr", "name": "bench"},
                               {"id": 1, "type": "nwr", "name": "bench", "node_name": "other bench"}],
                              [{"source": 0, "target": 1, "type": "distance", "value": "10 m"}]), INDEX, COLOURS)
    assert [n["name"] for n in imr["nodes"]] == ["bench", "other bench"]
    assert imr["edges"] == [{"source": 0, "target": 1, "type": "distance", "value": "10 m"}]


def test_alternatives_are_one_node_with_an_or_of_each_names_filters():
    # CAP-c12
    imr = gold.gold_imr(query([{"id": 0, "type": "nwr", "name": "cafe", "alternatives": ["bench"]}]), INDEX, COLOURS)
    assert len(imr["nodes"]) == 1
    assert imr["nodes"][0]["filters"] == [{"or": [INDEX["cafe"][0], INDEX["bench"][0]]}]


def test_an_intersects_edge_is_kept_and_read_as_a_shared_point():
    # CAP-c6
    entities = [{"id": 0, "type": "nwr", "name": "cafe"}, {"id": 1, "type": "nwr", "name": "bench"}]
    imr = gold.gold_imr(query(entities, [{"source": 0, "target": 1, "type": "intersects"}]), INDEX, COLOURS)
    assert imr["edges"] == [{"source": 0, "target": 1, "type": "intersects"}]
    assert "ST_Intersects(u0.geom, u1.geom)" in gold.reference_sql(imr)


def test_the_finer_terms_are_kept_and_read_in_sql():
    # CAP-c8 to CAP-c14
    entities = [{"id": 0, "type": "nwr", "name": "cafe", "size": {"min_area": "1 ha"}, "top": {"n": 2, "by": "area"}},
                {"id": 1, "type": "nwr", "name": "bench"}]
    relations = [{"source": 0, "target": 1, "type": "distance", "value": "100 m", "negate": True}]
    imr = gold.gold_imr(query(entities, relations), INDEX, COLOURS)
    assert imr["nodes"][0]["size"] == {"min_area": "1 ha"} and imr["nodes"][0]["top"] == {"n": 2, "by": "area"}
    assert imr["edges"][0]["negate"] is True
    sql = gold.reference_sql(imr)
    assert "NOT EXISTS (SELECT 1 FROM u1 AS ut WHERE" in sql                     # none within
    assert "ST_Area(p.geom::geography) >= 10000.0" in sql                        # 1 ha
    assert "ORDER BY ST_Area(u0.geom::geography) DESC NULLS LAST, uid LIMIT 2" in sql
    assert "SELECT 1 AS node" not in sql            # the absent object is no result of its own


def test_counts_a_direction_and_a_minimum_distance_are_conditions_of_the_join():
    entities = [{"id": 0, "type": "nwr", "name": "cafe"}, {"id": 1, "type": "nwr", "name": "bench"}]
    plain = {"source": 0, "target": 1, "type": "distance", "value": "100 m"}
    sql = gold.reference_sql(gold.gold_imr(query(entities, [{**plain, "min_count": 3}]), INDEX, COLOURS))
    assert ") >= 3" in sql and "SELECT 1 AS node" in sql                          # joined: the benches are results too
    sql = gold.reference_sql(gold.gold_imr(query(entities, [{**plain, "max_count": 1}]), INDEX, COLOURS))
    assert ") <= 1" in sql and "SELECT 1 AS node" not in sql                     # at most: none is needed
    sql = gold.reference_sql(gold.gold_imr(query(entities, [{**plain, "direction": "west", "min_value": "20 m"}]),
                                           INDEX, COLOURS))
    assert "ST_Azimuth" in sql and "radians(270)" in sql and "NOT ST_DWithin" in sql


def test_a_part_of_an_area_is_a_window_on_its_outline():
    window = gold.part_window("G", "northeast")
    assert window.startswith("ST_MakeEnvelope((") and window.endswith("ST_XMax(G), ST_YMax(G), 4326)")
    assert gold.imr_area_of({"type": "area", "value": "Bonn", "part": "north"}) == {
        "type": "area", "value": "Bonn", "part": "north"}


def test_unknown_bundle_fails_loudly():
    with pytest.raises(gold.GoldError):
        gold.gold_imr(query([{"id": 0, "type": "nwr", "name": "unicorn stable"}]), INDEX, COLOURS)


def test_leaf_sql_reads_each_operator():
    assert gold.filter_sql({"key": "building", "operator": "=", "value": "***ANY***"}) == "(tags ? 'building')"
    assert "pg_temp.metres" in gold.filter_sql({"key": "height", "operator": ">", "value": "100 ft"})
    assert "30.48" in gold.filter_sql({"key": "height", "operator": ">", "value": "100 ft"})
    assert "pg_temp.num" in gold.filter_sql({"key": "lanes", "operator": ">", "value": "4"})
    name = gold.filter_sql({"key": "name", "operator": "~", "value": "O'Café"})
    assert "strpos(lower(e.v)" in name and "'o''café'" in name
    eq = gold.filter_sql({"key": "cuisine", "operator": "=", "value": "pizza"})
    assert "regexp_split_to_array" in eq
    with pytest.raises(gold.GoldError):
        gold.filter_sql({"key": "cuisine", "operator": "=", "value": "***example***"})


def test_reference_sql_keeps_the_contains_direction_and_distinct_objects():
    imr = gold.gold_imr(query([{"id": 0, "type": "nwr", "name": "park"}, {"id": 1, "type": "nwr", "name": "bench"},
                               {"id": 2, "type": "nwr", "name": "bench", "node_name": "other bench"}],
                              [{"source": 0, "target": 1, "type": "contains"},
                               {"source": 1, "target": 2, "type": "distance", "value": "10 m"}]), INDEX, COLOURS)
    sql = gold.reference_sql(imr)
    assert "ST_Covers(u0.geom, u1.geom)" in sql
    assert "ST_DWithin(u1.geom::geography, u2.geom::geography, 10.0)" in sql
    assert "u1.uid <> u2.uid" in sql and "u0.uid <> u2.uid" in sql
    assert "{area}" in sql and "ST_Intersects(p.geom, area.g)" in sql


def test_reference_sql_clusters_in_the_utm_zone():
    imr = gold.gold_imr(query([{"id": 0, "type": "cluster", "name": "bench", "minPoints": 3,
                                "maxDistance": "0.02 km"}]), INDEX, COLOURS)
    sql = gold.reference_sql(imr)
    assert "ST_ClusterDBSCAN(ST_Transform(geom, {utm}), eps := 20.0, minpoints := 3)" in sql


def test_two_cluster_nodes_keep_their_clusters_apart():
    imr = gold.gold_imr(query([{"id": 0, "type": "cluster", "name": "bench", "minPoints": 3, "maxDistance": "20 m"},
                               {"id": 1, "type": "cluster", "name": "bench", "minPoints": 2, "maxDistance": "50 m"}],
                              [{"source": 0, "target": 1, "type": "distance", "value": "100 m"}]), INDEX, COLOURS)
    sql = gold.reference_sql(imr)
    # cluster 0 of node 0 and cluster 0 of node 1 had the same id 'cluster/0', so "u0.uid <> u1.uid"
    # kept them apart as if they were one object
    assert "'cluster/0/' || cid AS uid" in sql and "'cluster/1/' || cid AS uid" in sql
    assert "u0.uid <> u1.uid" in sql


def test_utm_zone_of_an_outline():
    bonn = {"type": "Polygon", "coordinates": [[[7.0, 50.6], [7.2, 50.6], [7.2, 50.8], [7.0, 50.6]]]}
    skopje = {"type": "MultiPolygon", "coordinates": [[[[21.3, 41.9], [21.5, 41.9], [21.5, 42.1], [21.3, 41.9]]]]}
    assert gold.utm_epsg(bonn) == 32632
    assert gold.utm_epsg(skopje) == 32634


@pytest.mark.parametrize("block, tags, expected", [
    ({"key": "height", "operator": ">", "value": "100 ft"}, {"height": "31 m"}, True),
    ({"key": "height", "operator": ">", "value": "100 ft"}, {"height": "30"}, False),
    ({"key": "height", "operator": "<", "value": "20 m"}, {"height": "60'"}, True),
    ({"key": "height", "operator": "=", "value": "30 m"}, {"height": "30.0"}, True),
    ({"key": "height", "operator": ">", "value": "5 m"}, {"height": "tall"}, False),
    ({"key": "lanes", "operator": ">", "value": "4"}, {"lanes": "6"}, True),
    ({"key": "cuisine", "operator": "=", "value": "pizza"}, {"cuisine": "italian;pizza"}, True),
    ({"key": "cuisine", "operator": "=", "value": "pizza"}, {"cuisine": "Pizza"}, True),
    ({"key": "name", "operator": "~", "value": "зегин"}, {"name": "Аптека Зегин"}, True),
    ({"key": "playground", "operator": "=", "value": "***any***"}, {"playground": "swing"}, True),
    # CAP-c5: starts with, ends with, the other names, the German spellings
    ({"key": "name", "operator": "~", "value": "Grund*"}, {"name": "Grundschule Nord"}, True),
    ({"key": "name", "operator": "~", "value": "Grund*"}, {"name": "Städtische Grundschule"}, False),
    ({"key": "name", "operator": "~", "value": "*schule"}, {"name": "Grundschule Nord"}, False),
    ({"key": "name", "operator": "~", "value": "*schule"}, {"name": "Nord Grundschule"}, True),
    ({"key": "name", "operator": "~", "value": "*schule*"}, {"name": "Grundschule Nord"}, True),
    ({"key": "name", "operator": "~", "value": "Ohrid Museum"}, {"name": "Музеј", "name:en": "Ohrid Museum"}, True),
    ({"key": "name", "operator": "~", "value": "Bridge"}, {"name": "Brücke", "alt_name": "Kennedy Bridge"}, True),
    ({"key": "name", "operator": "~", "value": "Bridge"}, {"name": "Brücke", "name:etymology": "Bridge"}, False),
    ({"key": "brand", "operator": "~", "value": "Bridge"}, {"name": "Bridge"}, False),
    ({"key": "name", "operator": "~", "value": "Kennedybruecke"}, {"name": "Kennedybrücke"}, True),
    ({"key": "name", "operator": "~", "value": "Straße"}, {"name": "Hauptstrasse"}, True),
    ({"or": [{"key": "a", "operator": "=", "value": "x"}, {"and": [{"key": "b", "operator": "=", "value": "y"},
                                                                    {"key": "c", "operator": "=", "value": "z"}]}]},
     {"b": "y", "c": "z"}, True),
])
def test_python_reading_of_filters(block, tags, expected):
    assert gold.evaluate(block, tags) is expected


def cases(n_per_category=10):
    rows = []
    for category in ("basic", "cluster", "limit"):
        for i in range(n_per_category):
            rows.append({"id": f"{category}{i:02d}", "category": category, "sentence": "x"})
    return rows


def test_split_is_seeded_and_seventy_thirty_per_category():
    first, second = gold.split(cases()), gold.split(cases())
    assert first == second
    for category in ("basic", "cluster", "limit"):
        dev = [k for k, v in first.items() if k.startswith(category) and v == "dev"]
        assert len(dev) == 7
    assert gold.split(cases(), seed=5) != first


def test_a_new_case_gets_its_split_without_moving_the_others(tmp_path):
    rows = cases()
    first = gold.split(rows)
    picked = gold.quick(rows, first, size=9)
    path = tmp_path / "split.jsonl"
    gold.write_frozen(rows, first, picked, path)
    frozen = gold.read_frozen(path)
    assert gold.split(rows, frozen=frozen) == first and gold.quick(rows, first, frozen=frozen) == sorted(picked)
    # the unfrozen split of eleven basic cases moves old ones; the frozen one does not
    more = rows + [{"id": "basic10", "category": "basic", "sentence": "x"},
                   {"id": "dialogue1", "category": "dialogue", "turns": ["x", "y"]}]
    assert any(gold.split(more)[k] != v for k, v in first.items())
    after = gold.split(more, frozen=frozen)
    assert {k: after[k] for k in first} == first
    assert after["basic10"] == "heldout"     # basic had 7 dev of 10: 70 %, so the next one is held out
    assert after["dialogue1"] == "dev"       # a new category starts in dev
    assert gold.quick(more, after, frozen=frozen) == sorted(picked)   # no new case enters quick


def test_the_frozen_split_is_the_one_of_the_sets():
    from e2e.cases import CASES_DIR
    frozen = gold.read_frozen()
    sources = gold.load_source()
    assert {c["id"] for c in sources} == set(frozen)
    for name in ("dev", "heldout", "dialogues"):
        for line in (CASES_DIR / f"{name}.jsonl").read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            assert frozen[row["id"]]["split"] == row["split"], row["id"]
    quick = {json.loads(line)["id"] for line in (CASES_DIR / "quick.jsonl").read_text().splitlines() if line}
    assert quick == {i for i, row in frozen.items() if row["quick"]}
    assignment = gold.split(sources, frozen=frozen)
    assert set(gold.quick(sources, assignment, frozen=frozen)) == quick


def test_quick_spreads_over_the_categories():
    rows = cases()
    picked = gold.quick(rows, gold.split(rows), size=9)
    assert len(picked) == 9
    assert {p.rstrip("0123456789") for p in picked} == {"basic", "cluster", "limit"}
    assert all(gold.split(rows)[p] == "dev" for p in picked)


def test_source_rules(tmp_path: Path):
    path = tmp_path / "cases.jsonl"
    path.write_text(json.dumps({"id": "a", "category": "limit", "sentence": "x", "expect": "limit"}) + "\n")
    assert gold.load_source(path)[0]["id"] == "a"
    path.write_text(json.dumps({"id": "a", "category": "basic", "sentence": "x"}) + "\n")
    with pytest.raises(gold.GoldError):
        gold.load_source(path)        # neither a query nor a limit
    line = json.dumps({"id": "a", "category": "basic", "sentence": "x", "query": query([])})
    path.write_text(line + "\n" + line + "\n")
    with pytest.raises(gold.GoldError):
        gold.load_source(path)        # duplicate id


def test_case_line_carries_the_gold_and_the_area():
    case = {"id": "g1", "category": "basic", "sentence": "cafes in Bonn",
            "query": query([{"id": 0, "type": "nwr", "name": "cafe"}]), "note": "n"}
    imr = gold.gold_imr(case["query"], INDEX, COLOURS)
    line = gold.case_line(case, imr, "dev")
    assert line["areas"] == ["Bonn"] and line["split"] == "dev"
    assert line["gold"] == {"expect": "query", "query": case["query"], "imr": imr, "note": "n"}
    limit = gold.case_line({"id": "g2", "category": "limit", "sentence": "weather", "expect": "limit",
                            "limit": "external_data"}, None, "heldout")
    assert limit["gold"] == {"expect": "limit", "limit": "external_data"} and "areas" not in limit


def test_a_build_for_one_database_keeps_the_others_counts_in_the_sets(tmp_path, monkeypatch):
    """`gold build --db osm_full` rewrote the sets with osm_full's counts only (found in session 25)."""
    from e2e import gold
    monkeypatch.setattr(gold, "GOLD_DIR", tmp_path)
    monkeypatch.setattr(gold, "SQL_DIR", tmp_path / "sql")
    monkeypatch.setattr(gold, "CASES_DIR", tmp_path)
    case = {"id": "g001", "sentence": "cafes in Bonn", "category": "basic",
            "query": {"area": {"type": "area", "value": "Bonn"}, "entities": [{"id": 0, "type": "nwr", "name": "cafe"}]}}
    monkeypatch.setattr(gold, "load_source", lambda: [case])
    monkeypatch.setattr(gold, "load_index", lambda path: None)
    monkeypatch.setattr(gold, "load_colours", lambda path: None)
    monkeypatch.setattr(gold, "GeocodeCache", lambda folder: None)
    monkeypatch.setattr(gold, "gold_imr", lambda query, index, colours: {"area": query["area"], "nodes": []})
    monkeypatch.setattr(gold, "reference_sql", lambda imr: "SELECT 1")
    monkeypatch.setattr(gold, "area_sql", lambda c, geocoder: ("area", 32632))
    monkeypatch.setattr(gold, "run_reference", lambda db, text, area, utm: {"ids": {"0": ["node/1", "node/2"]}, "units": {}})
    monkeypatch.setattr(gold, "read_frozen", lambda: {})
    monkeypatch.setattr(gold, "write_frozen", lambda *a, **k: None)
    monkeypatch.setattr(gold, "split", lambda cases, frozen=None: {"g001": "dev"})
    monkeypatch.setattr(gold, "quick", lambda cases, assignment, frozen=None: [])
    (tmp_path / "ids.osm_prod.jsonl").write_text(
        '{"id": "g001", "db": "osm_prod", "stable": true, "counts": {"0": 1}, "units": {}, "sha": "x", "ids": {"0": ["node/1"]}}\n')
    settings = type("S", (), {"geocode_dir": tmp_path})()
    assert gold.build(settings, tmp_path, tmp_path, databases=("osm_full",), log=lambda *a: None) == 0
    line = json.loads((tmp_path / "dev.jsonl").read_text().splitlines()[0])
    assert line["gold"]["counts"] == {"osm_prod": {"0": 1}, "osm_full": {"0": 2}}


def test_the_reference_sql_of_a_name_reads_every_name_key():
    sql = gold.filter_sql({"key": "name", "operator": "~", "value": "Ma*"})
    assert "jsonb_each_text(tags)" in sql and "'alt_name'" in sql and "name:" in sql and "starts_with(" in sql
    assert gold.filter_sql({"key": "brand", "operator": "~", "value": "Ma*"}).count("jsonb_each_text") == 0


# A road or line number in the name test reads `ref` and the other *_ref keys, as a whole token

def test_ref_a_number_in_a_name_test_reads_the_ref_keys_as_a_whole_token():
    leaf = {"key": "name", "operator": "~", "value": "L124"}
    assert gold.evaluate(leaf, {"highway": "secondary", "ref": "L 124;L 183"}) is True
    assert gold.evaluate(leaf, {"highway": "secondary", "int_ref": "l-124"}) is True
    assert gold.evaluate(leaf, {"highway": "secondary", "ref": "L 1245"}) is False
    assert gold.evaluate({**leaf, "value": "106"}, {"route": "bus", "ref": "1067"}) is False
    assert gold.evaluate({**leaf, "value": "Talweg"}, {"ref": "Talweg"}) is False      # no digit: names only
    assert gold.evaluate({**leaf, "value": "L1*"}, {"ref": "L 124"}) is False         # "starts with" is a name test
    sql = gold.filter_sql(leaf)
    assert "'ref'" in sql and "'official_ref'" in sql and "= 'l124'" in sql
    assert "'ref'" not in gold.filter_sql({**leaf, "value": "Talweg"})


# CAP-c4: the opening-hours need and its plain reading

def test_the_needs_of_the_cases_are_read_against_the_pinned_monday(monkeypatch):
    from e2e import gold
    assert gold.opening_need("open now") == (0, 630)
    assert gold.opening_need("open sunday 10:00") == (6, 600)
    assert gold.opening_need("open friday") == (4, None)
    assert gold.opening_need("open 07:00") == (0, 420)
    assert gold.opening_need("24/7") is None and gold.opening_need("open 24/7") is None
    assert gold.opening_need("yes") is None


def test_the_plain_reading_of_opening_hours():
    from e2e.gold import open_at
    assert open_at("Mo-Sa 08:00-20:00; Su,PH off", 6, 600) is False
    assert open_at("Mo-Sa 08:00-20:00; Su,PH off", 0, 600) is True
    assert open_at("Mo-Fr 08:00-12:00,14:00-18:00", 2, 13 * 60) is False
    assert open_at("Fr 22:00-02:00", 5, 60) is True and open_at("Fr 22:00-02:00", 4, 60) is False
    assert open_at("Mo-Fr 08:00-18:00; We off", 2, 600) is False
    assert open_at("24/7", 3, 5) is True
    assert open_at("\"nach Vereinbarung\"", 1, 600) is False


def test_a_need_filter_is_sql_that_calls_the_function_and_python_that_reads_the_tag():
    from e2e import gold
    leaf = {"key": "opening_hours", "operator": "=", "value": "open sunday 10:00"}
    assert "spot_open_at((tags->>'opening_hours'), 6, 600)" in gold.filter_sql(leaf)
    assert gold.evaluate(leaf, {"opening_hours": "Mo-Su 08:00-20:00"}) is True
    assert gold.evaluate(leaf, {"opening_hours": "Mo-Sa 08:00-20:00"}) is False
    assert gold.evaluate({**leaf, "value": "24/7"}, {"opening_hours": "24/7"}) is True      # a plain equality


def test_s37_every_gold_imr_has_unique_node_names():
    """The query API refuses two nodes of the same name (duplicateNodeNames): g250's two streets
    were refused by `gold check` and the speed set until the second got its own node name."""
    for case in gold.load_source():
        if "query" not in case:
            continue
        names = [e.get("node_name") or e["name"] for e in case["query"]["entities"]]
        assert len({n.lower() for n in names}) == len(names), (case["id"], names)
