import copy
from pathlib import Path
import re
import pandas as pd
from benchmarking.utils import DIST_LOOKUP, compose_metric, metres
from collections import Counter

"""
Relation analysis utilities.

This module provides:
- `load_rel_spatial_terms`: Load and normalize a CSV mapping of relative spatial
  terms to distance categories.
- `RelationAnalyzer`: Compare gold vs. generated relations, including distance-
  and containment-type relations, distance values/metrics, and (optionally)
  relative spatial terms. Returns detailed counters plus a 'perfect' flag.

Expected data format (high level):
- reference_data / generated_data: dicts with keys:
    - 'relations': list of relation dicts, where each relation has fields like:
        {
          "type": "distance" | "dist" | "contains",
          "source": <entity_id or name>,
          "target": <entity_id or name>,
          "value": "<number> <metric>",            # for distance relations
          "spatial_term": "<term>" (optional)      # e.g., "north of", etc.
        }
    - 'entities': list of entities with 'id' and 'name' (for mapping IDs->names)
- full_paired_entities: list of (ref_entity_dict, gen_entity_dict) pairs where
  each entity dict includes at least 'id' and 'normalized_name'.
"""

# The distance table of the spatial terms ("near", "next to"), copied from kid2-spot-datageneration's
# datageneration/prompts/relative_spatial_terms.csv when the benchmark moved out of that repository.
RELATIVE_SPATIAL_TERMS = str(Path(__file__).resolve().parent / 'data' / 'relative_spatial_terms.csv')


def load_rel_spatial_terms(relative_spatial_terms_path: str):
    """
    Load relative spatial terms from a CSV and build a term→distance mapping.

    The CSV is expected to have at least the columns:
      - 'Vals': comma-separated terms/synonyms (e.g., "north of, to the north")
      - 'Dist': associated distance/label for those terms

    Whitespace around individual terms is stripped.

    Args:
        relative_spatial_terms_path: Path to the CSV file.

    Returns:
        dict[str, str]: Mapping from individual term (lowercase preserved as read)
        to its associated distance label.
    """
    relative_spatial_terms = pd.read_csv(relative_spatial_terms_path, sep=',').to_dict(orient='records')
    processed_rel_spatial_term_mapping = {}
    for relative_spatial_term in relative_spatial_terms:
        values = list(map(lambda x: x.rstrip().strip(), relative_spatial_term['Vals'].split(',')))
        relative_spatial_term_dist = relative_spatial_term['Dist']
        for value in values:
            processed_rel_spatial_term_mapping[value] = relative_spatial_term_dist
    return processed_rel_spatial_term_mapping

class RelationAnalyzer:
    """
    Compare relations between reference and generated structures.

    Responsibilities:
      - Load relative spatial terms and keep them as a lookup.
      - Normalize distances via `compose_metric`.
      - Compare distance relations (source/target unordered) and 'contains'
        relations (order matters).
      - Track correctness of relation edges, distance values/metrics, and
        optional spatial terms; determine a 'perfect' result flag.

    Notes:
        - The ends of gold and predicted relations are compared through the entity pairing
          `full_paired_entities` (list of (ref_entity, gen_entity) pairs), not by name.
        - For distance metric normalization, unknown metrics are mapped via
          `DIST_LOOKUP` as a fallback.
    """
    def __init__(self, relative_spatial_terms: str=RELATIVE_SPATIAL_TERMS,
                 strict_spatial_terms: bool = False):
        """
        Initialize the analyzer and load relative spatial term mappings.

        Args:
            relative_spatial_terms: Path to the CSV of relative spatial terms.
            strict_spatial_terms: When True, a gold spatial term the prediction does not give
                (or gives from another distance class) makes the relations imperfect. Off by
                default: the terms are counted, but the perfect match stays as before.
        """
        self.rel_terms = {term.lower(): dist for term, dist in load_rel_spatial_terms(relative_spatial_terms).items() if term}
        self.strict_spatial_terms = strict_spatial_terms

    def compose_dist_metric(self, dist):
        """
        Normalize a distance string into (value, metric).

        Args:
            dist (str): Distance string, typically "<number> <metric>".

        Returns:
            tuple[str, str]: (value, metric) as produced by `compose_metric`.
        """
        if dist is None:
            return None, None
        return compose_metric(str(dist))

    @staticmethod
    def compass_direction(term):
        """The compass direction a term names ("north-east of", "northeast of" and "north east of"
        are "north-east"), or None."""
        words = re.findall(r'north|south|east|west', str(term).lower())
        return '-'.join(words) or None

    def same_spatial_term(self, ref_term, gen_term) -> bool:
        """True when the prediction gives the gold term (any case and spacing), or another term
        of the same distance class in the relative spatial terms table. A term with a compass
        direction matches only a term with the same direction: "north of" and "south of" share a
        distance class, not a meaning."""
        if not ref_term or not gen_term:
            return False
        ref_term = str(ref_term).strip().lower()
        gen_term = str(gen_term).strip().lower()
        if ref_term == gen_term:
            return True
        ref_direction, gen_direction = self.compass_direction(ref_term), self.compass_direction(gen_term)
        if ref_direction or gen_direction:
            return ref_direction == gen_direction
        return ref_term in self.rel_terms and self.rel_terms.get(gen_term) == self.rel_terms[ref_term]

    @staticmethod
    def relation_kind(rel_type):
        rel_type = str(rel_type or '').lower()
        if 'dist' in rel_type:
            return 'distance'
        if 'contain' in rel_type:
            return 'contains'
        return None

    def compare_relations(self, reference_data, generated_data, full_paired_entities):
        """
        Compare two relation lists (gold vs. generated) and compute metrics.

        Relations are compared through the entity pairing: an end of a gold relation and an end
        of a predicted relation are the same object when the two entities are paired in
        `full_paired_entities`. An end whose entity is not paired matches nothing (the raw ids
        of unpaired objects are not compared).

        Each predicted relation matches at most one gold relation. Distance relations: the order
        of source and target does not matter; among the matching predictions one with the same
        distance is preferred. Contains relations: the order matters. Predicted relations left
        over are invented ("hallucinated") and make the relations imperfect.

        Spatial terms: a gold term counts as correct when the matched prediction gives the same
        term or one of the same distance class. They decide the perfect match only with
        `strict_spatial_terms`.

        Args:
            reference_data (dict): Parsed gold YAML dict with 'entities' and 'relations'.
            generated_data (dict): Parsed generated YAML dict with 'entities' and 'relations'.
            full_paired_entities (list[tuple[dict, dict]] | None): Pairs (ref_entity, gen_entity).

        Returns:
            dict: Metrics summary containing:
                - total_rels, total_dist_rels, total_contains_rels (gold)
                - total_gen_rels, num_hallucinated_rels (predicted, and those matching nothing)
                - num_correct_rel_type (matched relations of the right kind and ends)
                - num_correct_dist_edges, num_correct_dist_rels, num_correct_contains_rels
                - total_relative_spatial_terms, num_correct_relative_spatial_terms
                - num_correct_dist_metric, num_correct_dist_value, num_correct_dist
                - relation_perfect_result (bool)

        Raises:
            Exception: If a reference relation has an unexpected 'type'.
        """
        ref_rels = (reference_data or {}).get('relations', None) or []
        gen_rels = (generated_data or {}).get('relations', None) or []
        if not isinstance(gen_rels, list):
            gen_rels = []
        gen_rels = [rel for rel in gen_rels if isinstance(rel, dict)]

        ref_ends = {}
        gen_ends = {}
        for pair_idx, (ref_ent, gen_ent) in enumerate(full_paired_entities or []):
            ref_ends.setdefault(str(ref_ent.get('id')), set()).add(pair_idx)
            gen_ends.setdefault(str(gen_ent.get('id')), set()).add(pair_idx)

        def ends(rel, mapping):
            return mapping.get(str(rel.get('source')), set()), mapping.get(str(rel.get('target')), set())

        total_rels = len(ref_rels)
        total_dist_rels = 0
        total_contains_rels = 0
        total_relative_spatial_terms = 0
        num_correct_dist_edges = 0
        num_correct_dist_rels = 0
        num_correct_contains_rels = 0
        num_correct_relative_spatial_terms = 0
        num_correct_dist_metric = 0
        num_correct_dist_value = 0
        num_correct_dist = 0
        num_wrong_spatial_terms = 0

        for ref_rel in ref_rels:
            kind = self.relation_kind(ref_rel.get('type'))
            if kind == 'distance':
                total_dist_rels += 1
            elif kind == 'contains':
                total_contains_rels += 1
            else:
                raise Exception(f'Invalid type:\n{ref_rel}')
            if ref_rel.get('spatial_term', None):
                total_relative_spatial_terms += 1

        remaining = list(range(len(gen_rels)))
        for ref_rel in ref_rels:
            kind = self.relation_kind(ref_rel.get('type'))
            ref_src, ref_trg = ends(ref_rel, ref_ends)
            candidates = []
            for gen_idx in remaining:
                gen_rel = gen_rels[gen_idx]
                if self.relation_kind(gen_rel.get('type')) != kind:
                    continue
                gen_src, gen_trg = ends(gen_rel, gen_ends)
                same_order = bool(ref_src & gen_src) and bool(ref_trg & gen_trg)
                swapped = bool(ref_src & gen_trg) and bool(ref_trg & gen_src)
                if same_order or (kind == 'distance' and swapped):
                    candidates.append(gen_idx)
            if not candidates:
                if ref_rel.get('spatial_term', None):
                    num_wrong_spatial_terms += 1
                continue

            if kind == 'contains':
                remaining.remove(candidates[0])
                num_correct_contains_rels += 1
                continue

            ref_dist_value, ref_dist_metric = self.compose_dist_metric(ref_rel.get('value'))
            ref_normalized_dist = f'{ref_dist_value} {ref_dist_metric}'
            ref_metres = metres(ref_rel.get('value'))

            def normalized(gen_idx):
                value, metric = self.compose_dist_metric(gen_rels[gen_idx].get('value'))
                return value, DIST_LOOKUP.get(metric, metric)

            def same_distance(gen_idx):
                # The same length, whatever its unit ("1.5 km" = "1500 m"); as written when a unit
                # is unknown. Two relations without a number in their value are not one distance.
                if ref_dist_value is None or normalized(gen_idx)[0] is None:
                    return False
                gen_metres = metres(gen_rels[gen_idx].get('value'))
                if ref_metres is not None and gen_metres is not None:
                    return ref_metres == gen_metres
                return '%s %s' % normalized(gen_idx) == ref_normalized_dist

            chosen = next((g for g in candidates if same_distance(g)), candidates[0])
            remaining.remove(chosen)
            gen_rel = gen_rels[chosen]
            num_correct_dist_edges += 1

            gen_dist_value, gen_dist_metric = normalized(chosen)
            if same_distance(chosen):
                num_correct_dist_value += 1
                num_correct_dist_metric += 1
                num_correct_dist += 1
                num_correct_dist_rels += 1
            elif ref_dist_value is not None and gen_dist_value is not None:
                if ref_dist_value == gen_dist_value:
                    num_correct_dist_value += 1
                if ref_dist_metric == gen_dist_metric:
                    num_correct_dist_metric += 1

            ref_spatial = ref_rel.get('spatial_term', None)
            if ref_spatial:
                if self.same_spatial_term(ref_spatial, gen_rel.get('spatial_term', None)):
                    num_correct_relative_spatial_terms += 1
                else:
                    num_wrong_spatial_terms += 1

        num_correct_rel_type = num_correct_contains_rels + num_correct_dist_edges
        num_hallucinated_rels = len(remaining)

        perfect_result = (num_correct_rel_type == total_rels and
                          total_dist_rels == num_correct_dist_rels and
                          total_contains_rels == num_correct_contains_rels and
                          num_hallucinated_rels == 0)
        if self.strict_spatial_terms and num_wrong_spatial_terms:
            perfect_result = False

        return dict(total_rels=total_rels,
                    total_dist_rels=total_dist_rels,
                    total_contains_rels=total_contains_rels,
                    total_gen_rels=len(gen_rels),
                    num_hallucinated_rels=num_hallucinated_rels,
                    num_correct_dist_rels=num_correct_dist_rels,
                    num_correct_dist_edges=num_correct_dist_edges,
                    num_correct_contains_rels=num_correct_contains_rels,
                    total_relative_spatial_terms=total_relative_spatial_terms,
                    num_correct_relative_spatial_terms=num_correct_relative_spatial_terms,
                    num_correct_dist_metric=num_correct_dist_metric,
                    num_correct_dist_value=num_correct_dist_value,
                    num_correct_dist=num_correct_dist,
                    num_correct_rel_type=num_correct_rel_type,
                    relation_perfect_result=perfect_result)
