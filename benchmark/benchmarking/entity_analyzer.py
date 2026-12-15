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

    def normalized_object_name(self, obj):
        """The name an object is grouped under: 'color' for colour keys, a brand without its
        'brand:' prefix, else the canonical name of the descriptor's bundle."""
        name = obj.get('name')
        name = '' if name is None else str(name).lower()
        if 'color' in name or 'colour' in name:
            name = 'color'
        if 'brand' in name:
            name = name.replace('brand:', '')
        else:
            name = self.normalization_with_descriptors(name)
        if isinstance(name, list):
            name = name[0]
        return name

    @staticmethod
    def _values(obj):
        """The values an object holds (its own and its properties'), to tell same-name objects apart."""
        values = set()
        if obj.get('value') is not None:
            values.add(str(obj['value']).lower())
        for prop in obj.get('properties') or []:
            if isinstance(prop, dict) and prop.get('value') is not None:
                values.add(str(prop['value']).lower())
        return values

    def pair_within(self, reference_group, predicted_group):
        """Pair the objects of one name group one to one: each gold object takes, of the predicted
        objects left, the one equal to it, else the one sharing most values (a property's name or
        brand, a property's number), else the one of the same type, else the first in order."""
        def equal(ref, pred):
            try:
                return normalize(copy.deepcopy(ref)) == normalize(copy.deepcopy(pred))
            except Exception:
                return False

        left = list(predicted_group)
        pairs = []
        for ref in reference_group:
            if not left:
                break
            ref_values = self._values(ref)
            best = max(left, key=lambda pred: (equal(ref, pred), len(ref_values & self._values(pred)),
                                               ref.get('type') == pred.get('type'), -left.index(pred)))
            left.remove(best)
            pairs.append((ref, best))
        return pairs

    def pair_objects(self, predicted_objs, reference_objs):
        """
        Pair entities (or properties) of the gold and the prediction.

        Objects are grouped by their normalized name (descriptor bundles, with the rules for
        'color' and 'brand'); the gold's and the prediction's groups are paired by meaning with
        `find_pairs_semantic`; inside two paired groups the objects are paired one to one
        (`pair_within`), so two objects with the same name or bundle stay two objects. What is
        left over on either side is unpaired.

        Args:
            predicted_objs: List of predicted objects (may be None/empty).
            reference_objs: List of reference objects.

        Returns:
            A 4-tuple:
                1) full_paired_entities (list[tuple[ref_obj, pred_obj]]), or None when nothing
                   was predicted.
                2) paired_objs (list[tuple[str, str]]): the normalized names of each pair.
                3) full_unpaired_objs (dict): {'reference': [objs], 'prediction': [objs]}.
                4) unpaired_objs (dict): {'reference': [names], 'prediction': [names]}, one
                   name per unpaired object.

        Values are lowercased strings when present.
        """
        predicted_objs = [obj for obj in self.lowerize(predicted_objs or []) if isinstance(obj, dict)]
        reference_objs = [obj for obj in self.lowerize(reference_objs or []) if isinstance(obj, dict)]

        def grouped(objs):
            groups = {}
            for obj in objs:
                if isinstance(obj.get('name'), int):
                    obj['name'] = str(obj['name'])
                if obj.get('name') is None:
                    obj['name'] = ''
                normalized_name = self.normalized_object_name(obj)
                obj['normalized_name'] = normalized_name
                groups.setdefault(normalized_name, []).append(obj)
            return groups

        reference_groups = grouped(reference_objs)
        predicted_groups = grouped(predicted_objs)

        if not predicted_objs:
            # A prediction without objects scores as "everything missing".
            unpaired_objs = {'prediction': [], 'reference': [o['normalized_name'] for o in reference_objs]}
            full_unpaired_objs = {'prediction': [], 'reference': list(reference_objs)}
            return None, None, full_unpaired_objs, unpaired_objs

        if reference_groups:
            paired_names, unpaired_names = find_pairs_semantic(reference_list=list(reference_groups),
                                                               prediction_list=list(predicted_groups))
        else:
            paired_names, unpaired_names = [], {'reference': [], 'prediction': list(predicted_groups)}

        full_paired_entities = []
        paired_objs = []
        full_unpaired_objs = {'reference': [], 'prediction': []}
        for reference_name, predicted_name in paired_names:
            references = reference_groups[reference_name]
            predictions = predicted_groups[predicted_name]
            pairs = self.pair_within(references, predictions)
            for ref_obj, pred_obj in pairs:
                full_paired_entities.append((ref_obj, pred_obj))
                paired_objs.append((reference_name, predicted_name))
            paired_ids = {id(obj) for pair in pairs for obj in pair}
            full_unpaired_objs['reference'] += [o for o in references if id(o) not in paired_ids]
            full_unpaired_objs['prediction'] += [o for o in predictions if id(o) not in paired_ids]
        for reference_name in unpaired_names['reference']:
            full_unpaired_objs['reference'] += reference_groups[reference_name]
        for predicted_name in unpaired_names['prediction']:
            full_unpaired_objs['prediction'] += predicted_groups[predicted_name]

        unpaired_objs = {side: [o['normalized_name'] for o in objs] for side, objs in full_unpaired_objs.items()}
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