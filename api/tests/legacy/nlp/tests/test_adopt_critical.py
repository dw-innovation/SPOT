"""The critical bugs of adopt_generation, with an invented tag search.

Cluster keys, a property without an operator, a bundle's fixed value, an unknown
colour, a dropped object keeps its relations. No service is called: `search_osm_tag` and
`fetch_color_bundles` are replaced by the invented index below.
"""

import asyncio
import copy

import pytest

from app import adopt_generation as adopt

PHARMACY = [{"or": [{"key": "amenity", "operator": "=", "value": "pharmacy"}]}]
BENCH = [{"or": [{"key": "amenity", "operator": "=", "value": "bench"}]}]
CAFE = [{"or": [{"key": "amenity", "operator": "=", "value": "cafe"}]}]
INDEX = {
    "pharmacy": PHARMACY,
    "bench": BENCH,
    "cafe": CAFE,
    "restaurant": [{"or": [{"key": "amenity", "operator": "=", "value": "restaurant"}]}],
    "building": [{"or": [{"key": "building", "operator": "=", "value": "***any***"}]}],
    "cuisine": [{"or": [{"key": "cuisine", "operator": "=", "value": "***example***"}]}],
    "height": [{"or": [{"key": "height", "operator": "=", "value": "***numeric***"}]}],
    "roof color": [{"or": [{"key": "roof:colour", "operator": "=", "value": "***example***"}]}],
    "roof shape": [{"or": [{"key": "roof:shape", "operator": "=", "value": "***ANY***"}]}],
    "wi-fi zone": [{"or": [{"key": "internet_access", "operator": "=", "value": "wlan"}]}],
    "outdoor seating": [{"or": [{"key": "leisure", "operator": "=", "value": "outdoor_seating"},
                                {"key": "outdoor_seating", "operator": "=", "value": "yes"}]}],
    "name": [{"or": [{"key": "name", "operator": "~", "value": "***example***"},
                     {"key": "brand", "operator": "~", "value": "***example***"}]}],
    "color": [{"or": [{"key": "colour", "operator": "=", "value": "***example***"},
                      {"key": "building:colour", "operator": "=", "value": "***example***"}]}],
    "drinking water": [{"or": [{"key": "amenity", "operator": "=", "value": "drinking_water"},
                               {"key": "drinking_water", "operator": "=", "value": "***example***"}]}],
}
COLOURS = {"brown": ["brown", "tan"], "red": ["red", "#ff0000"]}


@pytest.fixture(autouse=True)
def invented_services(monkeypatch):
    async def search(word):
        return [{"imr": copy.deepcopy(INDEX[word])}] if word in INDEX else []

    async def colour(word):
        return {"name": word, "color_values": COLOURS[word]} if word in COLOURS else None

    monkeypatch.setattr(adopt, "search_osm_tag", search)
    monkeypatch.setattr(adopt, "fetch_color_bundles", colour)


def run(parsed):
    return asyncio.run(adopt.adopt_generation(copy.deepcopy(parsed)))


def filters(node):
    return asyncio.run(adopt.build_filters(copy.deepcopy(node)))


def leaves(block):
    """The property leaf filters of a node built with properties: [{"and": [bundle, *props]}]."""
    return block[0]["and"][1:]


# the prompt writes minPoints / maxDistance, the code read minpoints / maxdistance.

def cluster_answer(**fields):
    return {"area": {"type": "area", "value": "invented town"},
            "entities": [{"id": 0, "name": "pharmacy", "type": "cluster", **fields}]}


def test_a_cluster_in_the_prompts_spelling_stays_a_cluster():
    node = run(cluster_answer(minPoints=3, maxDistance="200 m"))["imr"]["nodes"][0]
    assert node["type"] == "cluster"
    assert node["minPoints"] == 3 and node["maxDistance"] == "200 m"
    assert node["filters"] == [{"or": PHARMACY[0]["or"]}]


def test_the_lowercase_spelling_still_works():
    node = run(cluster_answer(minpoints=4, maxdistance="1 km"))["imr"]["nodes"][0]
    assert (node["type"], node["minPoints"], node["maxDistance"]) == ("cluster", 4, "1 km")


@pytest.mark.parametrize("given,expected", [
    ("3", 3), (3.0, 3), ("three", 3), ("a few", 3), ("several", 3), (" 5 ", 5), ("2.0", 2),
])
def test_min_points_becomes_a_whole_number(given, expected):
    node = run(cluster_answer(minPoints=given, maxDistance="50 m"))["imr"]["nodes"][0]
    assert node["minPoints"] == expected and isinstance(node["minPoints"], int)


def test_a_count_that_is_no_number_is_left_for_the_final_check():
    node = run(cluster_answer(minPoints="many", maxDistance="50 m"))["imr"]["nodes"][0]
    assert node["minPoints"] == "many"


@pytest.mark.parametrize("given,expected", [(50, "50 m"), (1.5, "1.5 m"), ("120", "120 m"),
                                            ("0.3 km", "0.3 km")])
def test_max_distance_is_a_string_with_a_unit(given, expected):
    node = run(cluster_answer(minPoints=2, maxDistance=given))["imr"]["nodes"][0]
    assert node["maxDistance"] == expected


def test_type_cluster_without_values_takes_the_prompts_defaults():
    node = run(cluster_answer())["imr"]["nodes"][0]
    assert (node["type"], node["minPoints"], node["maxDistance"]) == ("cluster", 2, "100 m")


def test_a_cluster_without_spacing_takes_its_relations_distance():
    answer = cluster_answer(minPoints=3)
    answer["entities"].append({"id": 1, "name": "cafe", "type": "nwr"})
    answer["relations"] = [{"source": 0, "target": 1, "type": "distance", "value": "300 m"}]
    imr = run(answer)["imr"]
    assert imr["nodes"][0]["maxDistance"] == "300 m"
    assert imr["edges"] == answer["relations"]


def test_count_without_type_is_a_cluster_and_a_plain_node_stays_plain():
    answer = {"area": {"type": "bbox"}, "entities": [
        {"id": 0, "name": "bench", "type": "nwr", "minPoints": 3, "maxDistance": "30 m"},
        {"id": 1, "name": "cafe", "type": "nwr", "maxDistance": "30 m"}]}
    nodes = run(answer)["imr"]["nodes"]
    assert nodes[0]["type"] == "cluster" and nodes[0]["minPoints"] == 3
    assert nodes[1]["type"] == "nwr" and "minPoints" not in nodes[1]


def test_the_cluster_passes_the_final_imr_check():
    import importlib
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
    try:
        check = importlib.import_module("imr_check")
        for given in ("3", 3.0, "three"):
            imr = run(cluster_answer(minPoints=given, maxDistance=200))["imr"]
            assert check.imr_problem(imr) is None, given
    finally:
        sys.path.pop(0)


# a property without an operator became a literal "***example***" filter.

def test_a_value_without_an_operator_is_used_with_the_bundles_operator():
    props = leaves(filters({"id": 0, "name": "restaurant", "type": "nwr",
                            "properties": [{"name": "cuisine", "value": "italian"}]}))
    assert props == [{"key": "cuisine", "operator": "=", "value": "italian"}]


def test_a_name_without_an_operator_keeps_the_fuzzy_match():
    props = leaves(filters({"id": 0, "name": "cafe", "type": "nwr",
                            "properties": [{"name": "name", "value": "Mondschein"}]}))
    assert props == [{"or": [{"key": "name", "operator": "~", "value": "Mondschein"},
                             {"key": "brand", "operator": "~", "value": "Mondschein"}]}]


def test_an_empty_operator_keeps_the_bundles_operator():
    props = leaves(filters({"id": 0, "name": "cafe", "type": "nwr",
                            "properties": [{"name": "name", "operator": "", "value": "Mond"}]}))
    assert {leaf["operator"] for leaf in props[0]["or"]} == {"~"}


@pytest.mark.parametrize("prop", [{"name": "cuisine"}, {"name": "cuisine", "operator": "="},
                                  {"name": "cuisine", "operator": "=", "value": ""}],
                         ids=["bare", "operator only", "empty value"])
def test_a_property_without_a_value_means_the_tag_is_present(prop):
    props = leaves(filters({"id": 0, "name": "restaurant", "type": "nwr", "properties": [prop]}))
    assert props == [{"or": [{"key": "cuisine", "operator": "=", "value": "***any***"}]}]


def test_a_boolean_property_keeps_its_tags():
    props = leaves(filters({"id": 0, "name": "cafe", "type": "nwr",
                            "properties": [{"name": "outdoor seating"}]}))
    assert props == INDEX["outdoor seating"]


def test_no_placeholder_is_left_in_any_filter():
    imr = run({"area": {"type": "bbox"}, "entities": [
        {"id": 0, "name": "cafe", "type": "nwr", "properties": [
            {"name": "name"}, {"name": "height"}, {"name": "cuisine", "value": "greek"}]}]})["imr"]
    text = str(imr)
    assert "***example***" not in text and "***numeric***" not in text


# a bundle's fixed value was overwritten by the model's value.

def test_a_single_fixed_tag_keeps_its_value():
    props = leaves(filters({"id": 0, "name": "cafe", "type": "nwr",
                            "properties": [{"name": "wi-fi zone", "operator": "=", "value": True}]}))
    assert props == [{"key": "internet_access", "operator": "=", "value": "wlan"}]


def test_a_single_placeholder_takes_the_value_and_operator():
    props = leaves(filters({"id": 0, "name": "building", "type": "nwr",
                            "properties": [{"name": "height", "operator": ">", "value": "20 m"}]}))
    assert props == [{"key": "height", "operator": ">", "value": "20 m"}]


def test_an_any_placeholder_in_any_case_takes_the_value():
    props = leaves(filters({"id": 0, "name": "building", "type": "nwr",
                            "properties": [{"name": "roof shape", "operator": "=", "value": "flat"}]}))
    assert props == [{"key": "roof:shape", "operator": "=", "value": "flat"}]


def test_fixed_tags_next_to_a_placeholder_stay_fixed():
    props = leaves(filters({"id": 0, "name": "cafe", "type": "nwr",
                            "properties": [{"name": "drinking water", "operator": "=", "value": "no"}]}))
    assert props == [{"or": [{"key": "amenity", "operator": "=", "value": "drinking_water"},
                             {"key": "drinking_water", "operator": "=", "value": "no"}]}]



# a colour the colour index does not know crashed the request.

def colour_leaves(value):
    return leaves(filters({"id": 0, "name": "building", "type": "nwr",
                           "properties": [{"name": "color", "operator": "=", "value": value}]}))


def test_a_known_colour_takes_its_bundle():
    assert colour_leaves("brown") == [{"or": [
        {"key": "colour", "operator": "=", "value": "brown"},
        {"key": "building:colour", "operator": "=", "value": "brown"},
        {"key": "colour", "operator": "=", "value": "tan"},
        {"key": "building:colour", "operator": "=", "value": "tan"}]}]


def test_the_colour_is_looked_up_in_lower_case():
    assert colour_leaves("  Red ")[0]["or"][1]["value"] == "red"
    assert len(colour_leaves("Red")[0]["or"]) == 4


@pytest.mark.parametrize("value", ["turquoise", "Turquoise", "dark turquoise"])
def test_an_unknown_colour_is_searched_as_written(value):
    expected = " ".join(value.split()).lower()
    assert colour_leaves(value) == [{"or": [
        {"key": "colour", "operator": "=", "value": expected},
        {"key": "building:colour", "operator": "=", "value": expected}]}]


def test_an_empty_bundle_is_no_bundle(monkeypatch):
    async def empty(word):
        return {"name": word, "color_values": []}

    monkeypatch.setattr(adopt, "fetch_color_bundles", empty)
    assert colour_leaves("golden")[0]["or"][0]["value"] == "golden"


# an object without a tag match was dropped, its relations kept; the query API then
# rejected the whole query, and the user was not told.

def two_objects_and_a_lamp():
    return {"area": {"type": "area", "value": "invented town"}, "entities": [
        {"id": 0, "name": "cafe", "type": "nwr"},
        {"id": 1, "name": "pharmacy", "type": "nwr"},
        {"id": 2, "name": "invented lamp", "type": "nwr"}],
        "relations": [{"source": 0, "target": 1, "type": "dist", "value": "200 m"},
                      {"source": 0, "target": 2, "type": "distance", "value": "50 m"},
                      {"source": 2, "target": 1, "type": "contains"}]}


def test_a_dropped_object_takes_its_relations_with_it():
    result = run(two_objects_and_a_lamp())
    imr = result["imr"]
    assert [node["id"] for node in imr["nodes"]] == [0, 1]
    assert imr["edges"] == [{"source": 0, "target": 1, "type": "distance", "value": "200 m"}]


def test_the_user_hears_which_object_was_dropped():
    warnings = run(two_objects_and_a_lamp())["warnings"]
    assert len(warnings) == 1
    warning = warnings[0]
    assert warning["type"] == "objectDropped" and warning["name"] == "invented lamp"
    assert warning["relationsDropped"] == 2
    assert '"invented lamp"' in warning["message"] and "2 relations" in warning["message"]


def test_nothing_dropped_no_warning():
    answer = two_objects_and_a_lamp()
    answer["entities"].pop()
    answer["relations"] = answer["relations"][:1]
    assert run(answer)["warnings"] == []


def test_an_object_without_a_name_is_dropped_with_its_relation():
    answer = two_objects_and_a_lamp()
    answer["entities"][2] = {"id": 2}
    result = run(answer)
    assert len(result["imr"]["edges"]) == 1
    assert result["warnings"][0]["name"] is None
    assert "an object without a name" in result["warnings"][0]["message"]


def test_the_rest_of_the_query_passes_the_final_check():
    import importlib
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
    try:
        check = importlib.import_module("imr_check")
        assert check.imr_problem(run(two_objects_and_a_lamp())["imr"]) is None
    finally:
        sys.path.pop(0)


def test_the_endpoint_sends_the_warnings_on(monkeypatch, tmp_path):
    import importlib
    import sys
    from pathlib import Path

    from fastapi.testclient import TestClient

    app_dir = Path(__file__).resolve().parents[1] / "app"
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("invented prompt")
    for name, value in {"PROMPT_FILE": str(prompt), "LLMHUB_MODEL": "invented-model",
                        "LLMHUB_ENDPOINT": "http://127.0.0.1:9/v1", "LLMHUB_KEY": "invented-key",
                        "MONGO_URI": "mongodb://127.0.0.1:9/?serverSelectionTimeoutMS=100",
                        "MONGO_DB_NAME": "invented", "MONGO_COLLECTION_NAME": "invented",
                        "MAX_RETRIES": "1"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.chdir(tmp_path)
    monkeypatch.syspath_prepend(str(app_dir))
    for name in ("main", "llmhub_inference", "imr_check"):
        sys.modules.pop(name, None)
    main = importlib.import_module("main")
    adopted = run(two_objects_and_a_lamp())
    logged = []

    class Model:
        async def generate(self, sentence, environment):
            class Answer:
                status_code = 200
            return Answer()

        def get_raw_output(self, response):
            return "invented model output"

        async def adopt(self, raw_output):
            return adopted

    async def log(document):
        logged.append(document)

    monkeypatch.setattr(main, "log_to_mongodb", log)
    monkeypatch.setitem(main.MODEL_INFERENCES, "llmhub", Model())
    try:
        answer = TestClient(main.app).post("/transform-sentence-to-imr", json={
            "sentence": "Cafes near a pharmacy and an invented lamp", "model": "llmhub",
            "username": "test", "environment": "test"},
            headers={"X-Spot-Log-Consent": "yes"})  # the record keeps text only with the agreement
    finally:
        for name in ("main", "llmhub_inference", "imr_check"):
            sys.modules.pop(name, None)
    assert answer.status_code == 200
    assert answer.json()["warnings"] == adopted["warnings"]
    assert answer.json()["imr"]["edges"] == adopted["imr"]["edges"]
    assert logged[-1]["warnings"] == adopted["warnings"]


# edge cases

@pytest.mark.parametrize("given,expected", [
    ("at least 3", 3), ("At least three", 3), ("min. 4", 4), (">= 5", 5), ("3+", 3), ("3 or more", 3),
    ("more than 3", 4), ("> 2", 3),
])
def test_a_count_in_words_is_read(given, expected):
    node = run(cluster_answer(minPoints=given, maxDistance="50 m"))["imr"]["nodes"][0]
    assert node["minPoints"] == expected and isinstance(node["minPoints"], int)


@pytest.mark.parametrize("given", ["between 3 and 5", "3-5", "at least many"])
def test_a_count_that_is_no_single_number_is_still_left_for_the_final_check(given):
    assert run(cluster_answer(minPoints=given, maxDistance="50 m"))["imr"]["nodes"][0]["minPoints"] == given


@pytest.mark.parametrize("name", [None, "", "   ", 5])
def test_an_empty_name_is_the_models_fault(name):
    answer = two_objects_and_a_lamp()
    answer["entities"][1]["name"] = name
    with pytest.raises(adopt.AdoptFuncError, match="empty name"):
        run(answer)


def test_a_dropped_object_without_id_takes_its_relations_with_it():
    answer = two_objects_and_a_lamp()
    del answer["entities"][2]["id"]  # the relations still name it by its place, 2
    result = run(answer)
    assert result["imr"]["edges"] == [{"source": 0, "target": 1, "type": "distance", "value": "200 m"}]
    assert result["warnings"][0]["name"] == "invented lamp" and result["warnings"][0]["relationsDropped"] == 2


def test_a_dropped_object_without_id_whose_place_is_taken_keeps_the_relations():
    # ids 1, 2, 0 by hand: the object without id at place 1 cannot be told from the cafe (id 1)
    answer = {"area": {"type": "bbox"}, "entities": [
        {"id": 2, "name": "pharmacy"}, {"name": "invented lamp"}, {"id": 1, "name": "cafe"}],
        "relations": [{"source": 1, "target": 2, "type": "distance", "value": "50 m"}]}
    result = run(answer)
    assert len(result["imr"]["edges"]) == 1 and result["warnings"][0]["relationsDropped"] == 0
