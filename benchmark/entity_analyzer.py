import copy
import re
from thefuzz import fuzz
from autocorrect import Speller
from typing import Dict
from benchmarking.utils import find_pairs_semantic, are_dicts_equal, DIST_LOOKUP, normalize, compose_metric
from sklearn.metrics.pairwise import cosine_similarity

spell = Speller()

class EntityAndPropertyAnalyzer:
    """
    Analyze and compare entities & properties between reference (ground-truth)
    and predicted (generated) structures.

    Expected object schema (entity or property dictionaries):
        {
            "name": str | int,              # descriptor or property name
            "type": "nwr" | "cluster" | …,  # for entities (optional for properties)
            "value": str | int | float,     # for properties (optional)
            "properties": [ {...}, ... ]    # list of property dicts (optional)
        }

    The class provides normalization and fuzzy descriptor matching, pairing of
    predicted vs. reference objects, and rich comparison metrics (exact/weak
    matches, hallucinations, missing items, and property-level checks).
    """
    def __init__(self, descriptors):
        """
        Initialize the analyzer with descriptor bundles.

        Args:
            descriptors: A mapping from canonical descriptor name to a list of
                equivalent/related descriptor strings. Example:
                {
                    "color": ["color", "colour", "hue"],
                    "height": ["height", "tallness"]
                }
        """
        self.descriptors = descriptors
        self.color_descriptors = self.descriptors['color']
        self.color_descriptors.sort()

    def convert_values_to_string(self, data):
        """
        Normalize each item's 'name' and 'value' fields into lowercase strings.

        - item['name'] -> lowercase string
        - item['value'] -> string (lowercased) if present and was numeric or string

        Args:
            data: List of entity/property dicts to normalize in-place.

        Returns:
            The same list, with items normalized.
        """
        for item in data:
            item["name"] = item["name"].lower()
            if 'value' not in item:
                continue
            if isinstance(item['value'], (int, float)):
                item['value'] = str(item['value'])
            else:
                item['value'] = item['value'].lower()

        return data

    def check_equivalent_entities(self, descriptors, ref, gen):
        """
        (Deprecated) Replace generated entity/property descriptor variants with
        the reference canonical names based on descriptor bundles.

        This mutates a copy of `gen` so that labels equivalent to reference
        labels (within the same descriptor bundle) are unified to the reference
        names. Use `pair_objects` for the current approach.

        Args:
            descriptors: Map of canonical descriptor -> list of equivalents.
            ref: Reference entity list.
            gen: Generated entity list.

        Returns:
            A deep-copied and adjusted list of generated entities.
        """
        gen_copy = copy.deepcopy(gen)
        for r in ref:
            for id, g in enumerate(gen_copy):
                if 'name' not in g:
                    break
                if isinstance(g['name'], list):
                    g['name'] = g['name'][0]

                if r['name'] in descriptors:
                    equivalent_descriptors = descriptors.get(r['name'])
                else:
                    continue
                if g['name']:
                    if g['name'] in equivalent_descriptors:
                        g['name'] = r['name']

                if 'properties' in r and 'properties' in g:
                    props_r = self.convert_values_to_string(r.get('properties', []))
                    props_g = self.convert_values_to_string(g.get('properties', []))
                    for pr in props_r:
                        if pr['name'] not in descriptors:
                            continue
                        equivalent_properties = descriptors.get(pr['name'])
                        for id, pg in enumerate(props_g):
                            if pg['name'] in equivalent_properties:
                                props_g[id]['name'] = pr['name']

        return gen_copy

    def normalization_with_descriptors(self, obj_name):
        """
        Normalize an object/descriptor name using the provided bundles.

        - If `obj_name` matches a canonical key in `self.descriptors`, return
          the bundle list for that key.
        - Otherwise, attempt fuzzy matching (with spell correction fallback) to
          map to the closest canonical descriptor.
        - If no good match is found, return the original (lowercased) input.

        Args:
            obj_name: Raw descriptor name.

        Returns:
            Either a list of descriptors (bundle) or the normalized string.
        """
        obj_name = obj_name.lower()
        if obj_name not in self.descriptors:
            normalized_name = self.fuzzy_search(obj_name)
            if obj_name in normalized_name:
                normalized_name = obj_name
            else:
                corrected_name = spell(obj_name)
                normalized_name = self.fuzzy_search(corrected_name)
        else:
            normalized_name = self.descriptors[obj_name]
        return normalized_name

    def fuzzy_search(self, corrected_name):
        """
        Fuzzy-match a name against known descriptor keys and return a canonical.

        Uses token_set_ratio and a threshold > 80. Special-cases 'station' to
        avoid incorrect matches when the input contains a space.

        Args:
            corrected_name: Input name (ideally spell-corrected).

        Returns:
            Canonical descriptor string (first item of the matched bundle) if a
            confident match exists, else the original `corrected_name`.
        """
        best_match = None
        highest_score = 0
        for descriptor in self.descriptors:
            score = fuzz.token_set_ratio(descriptor.lower(), corrected_name)
            if score > highest_score and score > 80:
                highest_score = score
                # we do this, because station is under multiple descriptors, and lead wrong pairing!!!
                if ' ' in corrected_name and descriptor=='station':
                    continue
                best_match = descriptor


        if best_match:
            normalized_name = self.descriptors[best_match][0]
        else:
            normalized_name = corrected_name
        return normalized_name

    def lowerize(self,obj):
        if isinstance(obj, dict):
            return {k.lower(): self.lowerize(v) for k, v in obj.items()}
        elif isinstance(obj, list):
            return [self.lowerize(item) for item in obj]
        elif isinstance(obj, str):
            return obj.lower()
        else:
            return obj

    def pair_objects(self, predicted_objs, reference_objs):
        """
        Pair entities/properties by (normalized) names, handling duplicates.

        This builds mappings of normalized names for reference and predicted
        objects, applies descriptor normalization (with rules for 'color' and
        'brand'), and calls `find_pairs_semantic` to pair keys. It also tracks
        duplicates and constructs “full” paired/unpaired structures.

        Args:
            predicted_objs: List of predicted objects (may be None/empty).
            reference_objs: List of reference objects.

        Returns:
            A 4-tuple:
                1) full_paired_entities (list[tuple[ref_obj, pred_obj]]):
                   concrete object pairs for evaluation.
                2) paired_objs (list[tuple[str, str]]):
                   pairs of normalized names (ground_truth_name, predicted_name).
                3) full_unpaired_objs (dict):
                   {'reference': [unpaired_ref_objs...],
                    'prediction': [unpaired_pred_objs...]}
                4) unpaired_objs (dict[str, list[str]]):
                   {'reference': [unpaired_ref_names...],
                    'prediction': [unpaired_pred_names...]}

        Notes:
            - For properties with duplicates (same normalized name but different
              values), attempts to align by value when constructing pairs.
            - Values are lowercased strings when present.
        """
        # create a dictionary of reference entities and predicted entities, names will be the keys
        predicted_objs = self.lowerize(predicted_objs)
        reference_objs = self.lowerize(reference_objs)

        reference_obj_mapping = {}
        predicted_obj_mapping = {}
        duplicate_references = {}
        for reference_obj in reference_objs:
            reference_obj['name'] = reference_obj['name']
            normalized_name = reference_obj['name']
            if 'color' in normalized_name or 'colour' in normalized_name:
                normalized_name = 'color'
            if 'brand' in normalized_name:
                normalized_name = normalized_name.replace('brand:', '')
            else:
                normalized_name = self.normalization_with_descriptors(normalized_name)
            if isinstance(normalized_name, list):
                normalized_name = normalized_name[0]
            if 'value' in reference_obj:
                if isinstance(reference_obj['value'], str):
                    reference_obj['value'] = reference_obj['value'].lower()
            if normalized_name in reference_obj_mapping:
                print('==normalized name==')
                print(normalized_name)
                if normalized_name not in duplicate_references:
                    old_ref_obj = reference_obj_mapping[normalized_name]
                    if 'value' in old_ref_obj:
                        # this is for props
                        duplicate_references[normalized_name] = [old_ref_obj['value']]
                        duplicate_references[normalized_name].append(reference_obj['value'])
                    else:
                        duplicate_references[normalized_name] = [old_ref_obj]
                        duplicate_references[normalized_name].append(reference_obj)
            else:
                reference_obj_mapping[normalized_name] = reference_obj
                reference_obj['normalized_name'] = normalized_name
        if reference_objs:
            reference_obj['normalized_name'] = normalized_name.lower()

        if not predicted_objs:
            # Same four values as below, so that a prediction without entities scores as
            # "everything missing" instead of failing to unpack.
            unpaired_objs = {'prediction': [], 'reference': list(reference_obj_mapping.keys())}
            full_unpaired_objs = {'prediction': [], 'reference': list(reference_obj_mapping.values())}
            return None, None, full_unpaired_objs, unpaired_objs

        duplicate_predictions = []
        for predicted_obj in predicted_objs:
            if isinstance(predicted_obj['name'], int):
                predicted_obj['name'] = str(predicted_obj['name'])
            normalized_name = predicted_obj['name']
            if 'color' in normalized_name or 'colour' in normalized_name:
                normalized_name = 'color'
            if 'brand' in normalized_name:
                normalized_name = normalized_name.replace('brand:', '')
            else:
                normalized_name = self.normalization_with_descriptors(normalized_name)
            if isinstance(normalized_name, list):
                normalized_name = normalized_name[0]
            if 'value' in predicted_obj:
                if isinstance(predicted_obj['value'], str):
                    predicted_obj['value'] = predicted_obj['value'].lower()

            if normalized_name in predicted_obj_mapping:
                # check if we have duplicate props
                if normalized_name in reference_obj_mapping and 'value' in reference_obj_mapping[normalized_name]:
                    predicted_value = predicted_obj.get('value', None)
                    if reference_obj_mapping[normalized_name]['value'] == predicted_value:
                       old_predicted_obj = predicted_obj_mapping[normalized_name]
                       duplicate_predictions.append(old_predicted_obj)
                predicted_obj_mapping[normalized_name] = predicted_obj
                predicted_obj['normalized_name'] = normalized_name
                duplicate_predictions.append(predicted_obj)
            else:
                predicted_obj_mapping[normalized_name] = predicted_obj
                predicted_obj['normalized_name'] = normalized_name

        paired_objs, unpaired_objs = find_pairs_semantic(reference_list=list(reference_obj_mapping.keys()), prediction_list=list(predicted_obj_mapping.keys()))
        print('==paired objs==')
        print(paired_objs)

        print('==unpaired objs==')
        print(paired_objs)

        print('==duplicate predictions==')
        print(duplicate_predictions)
        for duplicate_prediction in duplicate_predictions:
            print('==duplicate prediction==')
            print(duplicate_prediction)
            unpaired_objs['prediction'].append(duplicate_prediction['normalized_name'])

        print('===unpaired objs===')
        print(unpaired_objs)

        full_paired_entities = [] # list of tuples
        for (ground_truth_name, predicted_obj_name) in paired_objs:
            pred_obj = predicted_obj_mapping[predicted_obj_name]
            if ground_truth_name in duplicate_references:
                duplicate_ref_values = duplicate_references[ground_truth_name]
                for duplicate_ref_value in duplicate_ref_values:
                    if 'value' in pred_obj:
                        if duplicate_ref_value == pred_obj['value']:
                            reference_obj_mapping[ground_truth_name]['value'] = duplicate_ref_value
                        else:
                            unpaired_objs['reference'].append(ground_truth_name)
                    else:
                        unpaired_objs['reference'].append(ground_truth_name)
            full_paired_entities.append(
                (reference_obj_mapping[ground_truth_name],pred_obj)
            )

        full_unpaired_objs = {
            'reference': [],
            'prediction': []
        }

        for reference_obj_name in unpaired_objs['reference']:
            full_unpaired_objs['reference'].append(reference_obj_mapping[reference_obj_name])

        print('predicted obj mapping')
        print(predicted_obj_mapping)

        for pred_obj_name in unpaired_objs['prediction']:
            print(pred_obj_name)
            full_unpaired_objs['prediction'].append(predicted_obj_mapping[pred_obj_name])

        return full_paired_entities, paired_objs, full_unpaired_objs, unpaired_objs

    def compose_height_value(self, height):
        """
        Split a height string into distance and metric.

        Expected format: "<distance> <metric>", e.g., "10 m" or "3.5 km".

        Args:
            height: Height string to split.

        Returns:
            (distance, metric) as strings.
        """
        heigh_splits = height.split(' ')
        dist = heigh_splits[0]
        metric = heigh_splits[1]
        return dist, metric

    def compare_entities(self, reference_entities, predicted_entities) -> Dict:
        """
        Compare two lists of entities and compute detailed match metrics.

        Performs:
            - Entity pairing (via `pair_objects`)
            - Exact/weak entity matches (including type checks for 'nwr'/'cluster')
            - Cluster-specific checks ('minpoints', 'maxdistance')
            - Property comparison (exact, height/cuisine/color specifics)
            - Hallucination (extra predictions) and missing counts

        Args:
            reference_entities: Ground-truth entity list.
            predicted_entities: Generated entity list.

        Returns:
            Tuple:
              (
                metrics_dict,
                full_paired_entities
              )

            where `metrics_dict` includes (abbrev):
                - total_ref_entities, total_properties, total_height_property,
                  total_cuisine_property, total_color_property, total_clusters
                - num_entity_match_perfect, num_entity_match_weak,
                  num_correct_entity_type
                - num_correct_cluster_points, num_correct_cluster_distance
                - num_correct_properties_perfect
                - num_hallucinated_entity, num_missing_entity
                - num_hallucinated_properties, num_missing_properties
                - num_correct_height, num_correct_height_metric,
                  num_correct_height_distance
                - num_correct_cuisine_properties, num_correct_color
                - entity_perfect_result (bool), props_perfect_result (bool)

            and `full_paired_entities` is a list of (ref_entity, pred_entity) tuples.

        Notes:
            - Name normalization includes special handling for color/brand.
            - Height comparisons additionally split distance vs. metric.
        """
        full_paired_entities, paired_entities, full_unpaired_entities, unpaired_entities = self.pair_objects(predicted_objs=predicted_entities, reference_objs=reference_entities)
        total_ref_entities = len(reference_entities)
        num_entity_match_perfect = 0
        num_entity_match_weak = 0
        num_correct_entity_type = 0 # entity type check nrw/cluster
        total_properties = 0
        total_height_property = 0
        total_cuisine_property = 0
        total_color_property= 0
        num_correct_cluster_distance = 0
        num_correct_cluster_points = 0
        num_correct_properties_perfect = 0
        # num_correct_properties_weak = 0
        num_hallucinated_properties = 0
        num_missing_properties = 0
        num_correct_height_metric = 0
        num_correct_height_distance = 0
        num_correct_height = 0
        num_correct_cuisine_properties = 0
        num_correct_color = 0
        entity_perfect_result = False
        props_perfect_result = False

        # hallucination check
        num_hallucinated_entity = len(unpaired_entities['prediction'])

        print('===reference entities===')
        print(reference_entities)
        print('===predicted entities===')
        print(predicted_entities)

        total_clusters = 0
        for ref_entity in reference_entities:
            if ref_entity['type'] == 'cluster':
                total_clusters+=1

            if 'properties' in ref_entity:
                ref_properties = ref_entity.get('properties')
                total_properties += len(ref_properties)

                for ref_property in ref_properties:
                    print(ref_property)
                    if 'height' == ref_property['name']:
                        total_height_property += 1

                    if 'cuisine' == ref_property['name']:
                        total_cuisine_property += 1

                    if 'color' in ref_property['name'] or 'colour' in ref_property['name'] or ref_property['name'] in self.color_descriptors:
                        total_color_property += 1

        for unpaired_ent in full_unpaired_entities['reference']:
            if 'properties' in unpaired_ent:
                num_missing_properties+=1

        for unpaired_ent in full_unpaired_entities['prediction']:
            if 'properties' in unpaired_ent:
                num_hallucinated_properties+=1

        if full_paired_entities:
            for (ref_ent, predicted_ent) in full_paired_entities:
                if are_dicts_equal(ref_ent, predicted_ent):
                    num_entity_match_perfect+=1
                if ref_ent['type'] == 'cluster':
                    ref_min_points = ref_ent.get('minpoints')
                    predicted_min_points = predicted_ent.get('minpoints')

                    if ref_min_points == predicted_min_points:
                        num_correct_cluster_points+=1

                    ref_max_distance = ref_ent.get('maxdistance')
                    predicted_max_distance = predicted_ent.get('maxdistance')

                    if ref_max_distance == predicted_max_distance:
                        num_correct_cluster_distance+=1

                if ref_ent['type'] == 'nwr' or ref_ent['type']=='cluster':
                    if ref_ent['type'] == predicted_ent['type']:
                        num_correct_entity_type+=1
                        num_entity_match_weak += 1

                if 'properties' in ref_ent:
                    ref_properties = ref_ent.get('properties')
                    ent_properties = predicted_ent.get('properties', None)

                    if not ent_properties:
                        num_missing_properties += len(ref_properties)
                        continue

                    full_paired_props, paired_props, full_unpaired_props, unpaired_props = self.pair_objects(
                        predicted_objs=ent_properties, reference_objs=ref_properties)
                    if not full_paired_props:
                        num_missing_properties += len(unpaired_props['reference'])
                    else:
                        for (ref_prop, ent_prop) in full_paired_props:
                            if are_dicts_equal(ref_prop, ent_prop):
                                num_correct_properties_perfect += 1
                            if 'height' == ref_prop['name']:
                                # Ipek: I commented here, because they are handled in are_dicts_equal
                                # ref_prop['value'] = str(ref_prop['value'])
                                # ent_prop['value'] = ent_prop.get('value', None)
                                # if ent_prop['value']:
                                #     ent_prop['value'] = str(ent_prop['value'])
                                if ref_prop['value'] == ent_prop['value']:
                                    num_correct_height+=1
                                ref_height_value, ref_height_metric = self.compose_height_value(ref_prop['value'])
                                pred_height_value, pred_height_metric = self.compose_height_value(ent_prop['value'])
                                if ref_height_value == pred_height_value:
                                    num_correct_height_distance+=1
                                if ref_height_metric == pred_height_metric:
                                    num_correct_height_metric+=1
                                # Ipek: I commented here, because they are handled in are_dicts_equal
                                # else:
                                #     pred_height_metric = DIST_LOOKUP.get(pred_height_metric, None)
                                #     if ref_height_metric == pred_height_metric:
                                #         num_correct_height_metric += 1
                            if 'cuisine' == ref_prop['name']:
                                if 'value' not in ent_prop:
                                    print(f'Mismatch between the props: {ref_prop} and {ent_prop}')
                                else:
                                    if ref_prop['value'] == ent_prop['value']:
                                        num_correct_cuisine_properties += 1

                            if 'color' in ent_prop['name'] or 'colour' in ent_prop['name']:
                                ent_prop_value = ent_prop.get('value', None)
                                ref_prop_value = ent_prop.get('value', None)
                                if ref_prop_value and (ent_prop_value == ref_prop_value):
                                    num_correct_color+=1
                            else:
                                if ent_prop['name'] in self.color_descriptors:
                                    if ent_prop['value'] == ref_prop['value']:
                                        num_correct_color += 1


                    # hallucinated prop
                    num_hallucinated_properties += len(unpaired_props['prediction'])
                    # missing prop
                    num_missing_properties += len(unpaired_props['reference'])

                    # if paired_props:
                    #     num_correct_properties_weak+=len(paired_props)
                else:
                    if 'properties' in predicted_ent:
                        num_hallucinated_properties+=len(predicted_ent['properties'])
            num_missing_entity = total_ref_entities - len(full_paired_entities)
        else:
            num_missing_properties = total_properties
            num_missing_entity = len(unpaired_entities['reference'])



        if (total_clusters == num_correct_cluster_points) and \
                (total_clusters == num_correct_cluster_distance) and \
                num_hallucinated_entity == 0 and \
                total_ref_entities == num_entity_match_perfect:
            entity_perfect_result = True

        if (num_hallucinated_properties == 0 ) and (total_properties == num_correct_properties_perfect):
            props_perfect_result = True

        return dict(
            total_color_property = total_color_property,
            total_clusters=total_clusters,
            total_properties=total_properties,
            total_cuisine_property=total_cuisine_property,
            total_ref_entities = total_ref_entities,
            num_entity_match_perfect = num_entity_match_perfect,
            num_entity_match_weak = num_entity_match_weak,
            num_correct_entity_type = num_correct_entity_type,
            num_correct_cluster_distance = num_correct_cluster_distance,
            num_correct_cluster_points = num_correct_cluster_points,
            num_correct_properties_perfect = num_correct_properties_perfect,
            # num_correct_properties_weak=num_correct_properties_weak,
            total_height_property = total_height_property,
            num_hallucinated_properties = num_hallucinated_properties,
            num_hallucinated_entity = num_hallucinated_entity,
            num_missing_properties=num_missing_properties,
            num_missing_entity=num_missing_entity,
            num_correct_height=num_correct_height,
            num_correct_height_metric = num_correct_height_metric,
            num_correct_height_distance = num_correct_height_distance,
            num_correct_cuisine_properties = num_correct_cuisine_properties,
            num_correct_color = num_correct_color,
            entity_perfect_result = entity_perfect_result,
            props_perfect_result = props_perfect_result
        ), full_paired_entities

    def sort_entities(self, entities1, entities2):
        """
        Sort two entity lists by case-insensitive 'name'.

        Args:
            entities1: First list of entities.
            entities2: Second list of entities.

        Returns:
            A tuple of (entities1_sorted, entities2_sorted).
        """
        entities1_sorted = sorted(entities1, key=lambda x: x['name'].lower())
        entities2_sorted = sorted(entities2, key=lambda x: x['name'].lower())
        return entities1_sorted, entities2_sorted