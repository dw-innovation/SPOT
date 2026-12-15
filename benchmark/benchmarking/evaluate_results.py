import copy
import enum
import numpy as np
import pandas as pd
import yaml
from argparse import ArgumentParser
from pydantic import BaseModel, Field
from tqdm import tqdm
from collections import Counter

from benchmarking.utils import write_output
from benchmarking.yaml_parser import validate_and_fix_yaml
from benchmarking.utils import load_key_table
from benchmarking.entity_analyzer import EntityAndPropertyAnalyzer
from benchmarking.relation_analyzer import RelationAnalyzer
from benchmarking.area_analyzer import AreaAnalyzer
from typing import Dict

"""
Benchmarking pipeline to compare YAML-structured predictions against gold labels.

This module:
- Parses/repairs YAML strings.
- Normalizes brand/name properties.
- Compares area, entities+properties, and relations via dedicated analyzers.
- Aggregates detailed metrics and writes per-item results and summary scores.

Inputs (CLI):
    --key_table_path         Path to the descriptor key table (for normalization).
    --gold_file_path         Path to the Excel file with gold labels.
    --gold_sheet_name        Sheet name in the gold Excel file.
    --pred_file_path         Path to a JSONL file with model predictions.
    --out_file_path          Output Excel file for per-item results.
    --out_file_path_sum      Output Excel file for aggregated summary metrics.
"""

# class ResultDataType(enum.Enum):
#     TRUE = 'TRUE'
#     FALSE = 'FALSE'
#     NOT_APPLICABLE = 'NOT_APPLICABLE'
#     # PARTIAL_TRUE = 'PARTIALLY_TRUE'


class Result(BaseModel, frozen=True):
    """
    Container for a single-row comparison outcome.

    Attributes:
        yaml_true_string: Original gold YAML string.
        yaml_pred_string: Original predicted YAML string (possibly post-cleanup).
        is_parsable_yaml: True if the prediction YAML was successfully parsed or repaired.
        is_perfect_match: True if area, entities+props, and relations all matched perfectly.
    """
    yaml_true_string: str = Field(...)
    yaml_pred_string: str = Field(...)
    is_parsable_yaml: bool = Field(description="True if yaml can be parsed, otherwise False",
                                             default=False)
    is_perfect_match: bool = Field(description="True if area, entities+props and relations are equal, otherwise False",
                                                default=False)

    def __getitem__(self, item):
        return getattr(self, item)


def is_parsable_yaml(yaml_string) -> bool:
    """
    Check whether a YAML string is parsable; attempt auto-fix if not.

    Tries `yaml.safe_load`; on failure, attempts `validate_and_fix_yaml`.

    Args:
        yaml_string: The YAML content as a string.

    Returns:
        (is_parsable, parsed_yaml):
            - is_parsable (bool): True iff `yaml.safe_load` succeeded.
              (Note: if repair succeeds, this flag still reflects the initial parse attempt.)
            - parsed_yaml (dict | list | None): Parsed YAML (from safe_load or repair),
              or None if neither path succeeded.
    """
    is_parsable = False
    parsed_yaml = None
    try:
        parsed_yaml = yaml.safe_load(yaml_string)
        is_parsable = True
    except Exception as e:
        try:
            parsed_yaml = validate_and_fix_yaml(yaml_string)
        except Exception as e:
            pass
    return is_parsable, parsed_yaml


# def prepare_relation(data) -> ResultDataType:
#     """
#     Check whether a YAML string is parsable; attempt auto-fix if not.
#
#     Tries `yaml.safe_load`; on failure, attempts `validate_and_fix_yaml`.
#
#     Args:
#         yaml_string: The YAML content as a string.
#
#     Returns:
#         (is_parsable, parsed_yaml):
#             - is_parsable (bool): True iff `yaml.safe_load` succeeded.
#               (Note: if repair succeeds, this flag still reflects the initial parse attempt.)
#             - parsed_yaml (dict | list | None): Parsed YAML (from safe_load or repair),
#               or None if neither path succeeded.
#     """
#     relations = copy.deepcopy(data["relations"])
#     prepped_relation = copy.deepcopy(data["relations"])
#     for id in range(len(data["relations"])):
#         srcs = [ent["name"].lower() for ent in data["entities"] if ent["id"] == relations[id]["source"]]
#         if len(srcs) > 0:
#             prepped_relation[id]["source"] = srcs[0]
#         else:
#             prepped_relation[id]["source"] = "-1"
#         trgts = [ent["name"].lower() for ent in data["entities"] if ent["id"] == relations[id]["target"]]
#         if len(trgts) > 0:
#             prepped_relation[id]["target"] = trgts[0]
#         else:
#             prepped_relation[id]["target"] = "-1"
#
#     return prepped_relation


# def compare_relations(reference_relations, predicted_relations) -> ResultDataType:
#     """
#     Compare two relation lists; order matters for 'contains', not for distance.
#
#     Args:
#         reference_relations: Gold relations list.
#         predicted_relations: Predicted relations list.
#
#     Returns:
#         Ratio of matched relations over total (float in [0, 1]).
#     """
#     if not predicted_relations:
#         return 0
#     total_relations = max(len(reference_relations), len(predicted_relations))
#     matches = 0
#     r1 = set()
#     r2 = set()
#     c1 = list()
#     c2 = list()
#     for id in range(len(reference_relations)):
#         if reference_relations[id]["type"] == "contains":
#             c1.append([reference_relations[id]["source"], reference_relations[id]["target"]])
#         elif reference_relations[id]["type"] == "dist" or reference_relations[id]["type"] == "distance":
#             # print('reference_relations!')
#             # print(reference_relations[id])
#             r1.add(frozenset({reference_relations[id]["source"], reference_relations[id]["target"], reference_relations[id]["value"]}))
#     for id in range(len(predicted_relations)):
#         # print(relations2[id])
#         if predicted_relations[id]["type"] == "contains":
#             c2.append([predicted_relations[id]["source"], predicted_relations[id]["target"]])
#         elif predicted_relations[id]["type"] == "dist" or predicted_relations[id]["type"] == "distance":
#             # print('predicted_relations!')
#             # print(predicted_relations[id])
#             r2.add(frozenset({predicted_relations[id]["source"], predicted_relations[id]["target"], predicted_relations[id]["value"]}))
#
#     r1 = Counter(r1)
#     r2 = Counter(r2)
#     for item in r1:
#         if item in r2:
#             matches += 1
#     c2_copy = copy.deepcopy(c2)
#     for c1_ in c1:
#         for id2, c2_ in enumerate(c2_copy):
#             if c1_ == c2_:
#                 c2_copy.pop(id2)
#                 matches += 1
#
#     return matches / total_relations

def normalize_name_brands(data):
    """
    Normalize 'brand:*' properties as 'name' to unify naming variants.

    Args:
        data: Parsed YAML dict with an 'entities' list.

    Returns:
        The same dict with in-place normalization applied.
    """
    for entity in data.get('entities', []):
        if 'properties' in entity:
            for prop in entity['properties']:
                if 'brand' in prop.get('name', ''):
                    prop['name'] = 'name'
    return data


def empty_lists_for_nulls(data):
    """`entities: null`, `relations: null` and `properties: null` read as empty: as no entities, no
    relations and no properties (they stopped the scoring run with a TypeError)."""
    if not isinstance(data, dict):
        return data
    for key in ('entities', 'relations'):
        if key in data and not isinstance(data[key], list):
            data[key] = []
    data['entities'] = [entity for entity in data.get('entities') or [] if isinstance(entity, dict)]
    for entity in data['entities']:
        if 'properties' in entity and not entity['properties']:
            del entity['properties']
        elif 'properties' in entity:
            entity['properties'] = [prop for prop in entity['properties'] if isinstance(prop, dict)] \
                if isinstance(entity['properties'], list) else []
    return data


def compare_yaml(area_analyzer: AreaAnalyzer, entity_and_prop_analyzer: EntityAndPropertyAnalyzer, relation_analyzer: RelationAnalyzer, yaml_true_string, yaml_pred_string) -> Dict:
    """
    Compare two YAML structures (gold vs. prediction) at area, entity/property, and relation levels.

    Steps:
        1) Parse/repair both YAML strings.
        2) Normalize brand/name fields.
        3) Compare areas, entities+properties, and relations using the provided analyzers.
        4) Merge all metrics into a single result dict and set `is_perfect_match` if all subsystems match.

    Args:
        area_analyzer: Analyzer for area-level comparison.
        entity_and_prop_analyzer: Analyzer for entity/property-level comparison.
        relation_analyzer: Analyzer for relation-level comparison.
        yaml_true_string: Gold YAML text.
        yaml_pred_string: Predicted YAML text (may contain artifacts like '</s>').

    Returns:
        dict with keys including (subset):
            - yaml_pred_string, yaml_true_string
            - is_perfect_match, is_parsable_yaml
            - area_* (from AreaAnalyzer)
            - entity/property metrics (from EntityAndPropertyAnalyzer)
            - relation_* (from RelationAnalyzer)
    """
    _, ref_data = is_parsable_yaml(yaml_true_string)
    print("!!!!", yaml_pred_string)
    yaml_pred_string = yaml_pred_string.replace('</s>', '')
    _is_parsable_yaml, generated_data = is_parsable_yaml(yaml_pred_string)
    if not isinstance(generated_data, dict):
        # An empty answer, plain text or a list: score it as a prediction with nothing in it
        # instead of stopping the whole run.
        generated_data = {}

    ref_data = empty_lists_for_nulls(ref_data)
    generated_data = empty_lists_for_nulls(generated_data)

    is_perfect_match = False
    ref_area = ref_data['area']
    gen_area = generated_data.get('area', None)

    results_area = area_analyzer.compare_area(ref_area, gen_area)
    ref_data = normalize_name_brands(ref_data)
    if generated_data:
        generated_data = normalize_name_brands(generated_data)

    ref_entities = ref_data.get('entities', None)
    gen_entities = None
    if generated_data:
        gen_entities = generated_data.get('entities', None)

    results_ents_props, full_paired_entities = entity_and_prop_analyzer.compare_entities(ref_entities,gen_entities)
    results_relations = relation_analyzer.compare_relations(ref_data, generated_data, full_paired_entities)
    if results_area['area_perfect_result'] and results_ents_props['props_perfect_result'] and results_ents_props['entity_perfect_result'] and results_relations['relation_perfect_result']:
        is_perfect_match = True

    # todo refactor this
    remaining_results = dict(yaml_pred_string=yaml_pred_string,
                  yaml_true_string=yaml_true_string,
                  is_perfect_match=is_perfect_match,
                  is_parsable_yaml=_is_parsable_yaml,
                             )
    all_results = remaining_results | results_area | results_ents_props | results_relations
    return all_results


def relation_scores(results: pd.DataFrame) -> Dict:
    """
    Relation scores over all rows of a results table (one row per sentence).

    Recall-type scores divide by the gold relations, `percentage_rel_precision` by the predicted
    ones; `num_hallucinated_rels` counts predicted relations that match no gold relation.
    """
    total_dist_rels = results['total_dist_rels'].sum()
    total_contains_rels = results['total_contains_rels'].sum()
    total_relative_spatial_terms = results['total_relative_spatial_terms'].sum()
    total_rels = results['total_rels'].sum()
    total_gen_rels = results['total_gen_rels'].sum()
    scores = {}
    scores['percentage_correct_rel_type'] = results['num_correct_rel_type'].sum() / total_rels
    scores['percentage_rel_recall'] = results['num_correct_rel_type'].sum() / total_rels
    scores['percentage_rel_precision'] = results['num_correct_rel_type'].sum() / total_gen_rels if total_gen_rels else np.nan
    scores['num_hallucinated_rels'] = results['num_hallucinated_rels'].sum()
    scores['percentage_correct_dist_rels'] = results['num_correct_dist_rels'].sum() / total_dist_rels
    scores['percentage_correct_contains_rels'] = results['num_correct_contains_rels'].sum() / total_contains_rels
    scores['percentage_correct_dist_value'] = results['num_correct_dist_value'].sum() / total_dist_rels
    scores['percentage_correct_dist_metric'] = results['num_correct_dist_metric'].sum() / total_dist_rels
    scores['percentage_correct_dist'] = results['num_correct_dist'].sum() / total_dist_rels
    scores['percentage_correct_relative_spatial_terms'] = results['num_correct_relative_spatial_terms'].sum() / total_relative_spatial_terms
    return scores


if __name__ == '__main__':
    parser = ArgumentParser()
    parser.add_argument('--key_table_path', type=str, required=True)
    parser.add_argument('--gold_file_path', type=str, required=True)
    parser.add_argument('--gold_sheet_name', type=str, required=True)
    parser.add_argument('--pred_file_path', type=str, required=True)
    parser.add_argument('--out_file_path', type=str, required=True)
    parser.add_argument('--out_file_path_sum', type=str, required=True)
    parser.add_argument('--strict_spatial_terms', action='store_true',
                        help='a gold spatial term the prediction does not give makes the relations imperfect')
    # parser.add_argument('--geolocations_file_path', help='Path to a file containing cities, countries, etc.')
    args = parser.parse_args()
    # geolocations_file_path = args.geolocations_file_path
    key_table_path = args.key_table_path
    out_file_path = args.out_file_path
    out_file_path_sum = args.out_file_path_sum
    pred_file_path = args.pred_file_path

    # todo: add colors
    meta_fields = ["1 entity", "2 entities", "3 entities", "distance relation", "area", "proporties",
                   "typos", "grammar mistakes", "rel spatial term", "cluster", "contains relation",
                   "brand/name as property", "brand/name standalone", "non-roman alphabet"]
    meta_results = dict.fromkeys(meta_fields, 0)
    meta_results_counter = dict.fromkeys(meta_fields, 0)

    predictions = pd.read_json(path_or_buf=pred_file_path, lines=True).to_dict(orient='records')

    gold_file_path = args.gold_file_path
    gold_sheet_name = args.gold_sheet_name
    gold_ds = pd.read_excel(gold_file_path, sheet_name=gold_sheet_name)
    gold_labels = gold_ds.to_dict(orient='records')

    area_analyzer = AreaAnalyzer()
    descriptors = load_key_table(path=args.key_table_path)
    entity_and_prop_analyzer = EntityAndPropertyAnalyzer(descriptors=descriptors)
    relation_analyzer = RelationAnalyzer(strict_spatial_terms=args.strict_spatial_terms)

    results = []
    for prediction, gold_label in tqdm(zip(predictions, gold_labels), total=len(gold_labels)):
        prediction['sentence'] = prediction['sentence'].strip().lower()
        gold_label['sentence'] = gold_label['sentence'].strip().lower()
        assert prediction['sentence'] == gold_label['sentence']

        yaml_pred_string = prediction['model_result']
        yaml_true_string = gold_label['YAML']

        result= {'sentence': prediction['sentence']}
        comparison_result = compare_yaml(
            area_analyzer=area_analyzer,
            relation_analyzer=relation_analyzer,
            entity_and_prop_analyzer=entity_and_prop_analyzer,
            yaml_true_string=yaml_true_string,
            yaml_pred_string=yaml_pred_string
        )

        result = result | comparison_result
        meta_vals = {key: gold_label[key] for key in meta_fields}
        results.append(result | meta_vals)

        for meta_field in meta_fields:
            if gold_label[meta_field] == 1:
                if result["is_perfect_match"]:
                    meta_results[meta_field] += 1
                    meta_results_counter[meta_field] += 1
                else:
                    meta_results_counter[meta_field] += 1

    for meta_field in meta_fields:
        if meta_results_counter[meta_field] == 0:
            del meta_results[meta_field]
        else:
            meta_results[meta_field] = meta_results[meta_field] / meta_results_counter[meta_field]

    evaluation_scores = {}
    results = pd.DataFrame(results)
    evaluation_scores['is_parsable_yaml'] = len(results[results['is_parsable_yaml'] == True]) / len(results)

    # Area Results
    total_area = results['total_area'].sum()
    total_bbox = results['total_bbox'].sum()
    total_name_area = results['total_name_area'].sum()
    evaluation_scores['percentage_correct_area'] = (results['num_correct_name_area'].sum()+ results['num_correct_bbox'].sum()) / total_area
    evaluation_scores['percentage_correct_bbox_area'] = results['num_correct_bbox'].sum() / total_bbox
    evaluation_scores['percentage_correct_name_area'] = results['num_correct_name_area'].sum() / total_name_area
    evaluation_scores['percentage_correct_area_type'] = results['num_correct_area_type'].sum() / total_area

    # Entity - Property Results
    total_ref_entities = results['total_ref_entities'].sum()
    evaluation_scores['entity_match_perfect_acc'] = results['num_entity_match_perfect'].sum() / total_ref_entities
    evaluation_scores['entity_match_weak_acc'] = results['num_entity_match_weak'].sum() / total_ref_entities
    evaluation_scores['percentage_correct_entity_type_acc'] = results['num_correct_entity_type'].sum() / total_ref_entities

    total_clusters = results['total_clusters'].sum()
    evaluation_scores['percentage_cluster_distance_acc'] = results['num_correct_cluster_distance'].sum() / total_clusters
    evaluation_scores['percentage_cluster_points_acc'] = results['num_correct_cluster_points'].sum() / total_clusters

    evaluation_scores["num_missing_entity"] = results['num_missing_entity'].sum()
    evaluation_scores["num_hallucinated_entity"] = results['num_hallucinated_entity'].sum()

    total_properties = results['total_properties'].sum()
    evaluation_scores['percentage_correct_properties_perfect_acc'] = results['num_correct_properties_perfect'].sum() / total_properties
    # evaluation_scores['percentage_correct_properties_weak_acc'] = results['num_correct_properties_weak'].sum() / total_properties

    total_height_property = results['total_height_property'].sum()
    evaluation_scores['percentage_correct_height_metric'] = results['num_correct_height_metric'].sum() / total_height_property
    evaluation_scores['percentage_correct_height_distance'] = results['num_correct_height_distance'].sum() / total_height_property
    evaluation_scores['percentage_correct_height'] = results['num_correct_height'].sum() / total_height_property

    total_cuisine_property = results['total_cuisine_property'].sum()
    evaluation_scores['percentage_correct_cuisine_property'] = results['num_correct_cuisine_properties'].sum() / total_cuisine_property

    total_color_property = results['total_color_property'].sum()
    evaluation_scores['percentage_correct_color_property'] = results['num_correct_color'].sum() / total_color_property

    evaluation_scores['num_hallucinated_properties'] = results['num_hallucinated_properties'].sum()
    evaluation_scores['num_missing_properties'] = results['num_missing_properties'].sum()

    # Relation Results
    evaluation_scores = evaluation_scores | relation_scores(results)

    evaluation_scores = evaluation_scores | meta_results

    for eval_type, eval_value in evaluation_scores.items():
        print(f'==={eval_type}===')
        print(eval_value)
    evaluation_scores = evaluation_scores | meta_results
    evaluation_scores = pd.DataFrame(evaluation_scores, index=[0])
    with pd.ExcelWriter(out_file_path) as writer:
        results.to_excel(writer)
    with pd.ExcelWriter(out_file_path_sum) as writer:
        evaluation_scores.to_excel(writer)
