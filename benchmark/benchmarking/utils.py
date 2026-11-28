import copy
import json
import os
import re
import random
from decimal import Decimal
import torch
import pandas as pd
import numpy as np
from rapidfuzz import process, fuzz
from sklearn.metrics.pairwise import cosine_similarity
from sentence_transformers import SentenceTransformer

model = SentenceTransformer("cross-encoder/nli-deberta-v3-base")


def split_descriptors(descriptors: str) -> set:
    """A pipe-delimited descriptor string as a set of lowercase descriptors ("Coffee| Café |COFFEE " →
    {"coffee", "café"}). Copied from kid2-spot-datageneration's datageneration/utils.py when the
    benchmark moved out of that repository, so the scorer needs nothing from it."""
    processed_descriptors = set()
    for descriptor in descriptors.split('|'):
        descriptor = descriptor.strip().lower()
        if descriptor:
            processed_descriptors.add(descriptor)
    return processed_descriptors

DIST_LOOKUP = {
    "centimeter": "cm",
    "centimeters": "cm",
    "centimetre": "cm",
    "centimetres": "cm",
    "meter": "m",
    "meters": "m",
    "metre": "m",
    "metres": "m",
    "kilometer": "km",
    "kilometers": "km",
    "kilometre": "km",
    "kilometres": "km",
    "inch": "in",
    "inches": "in",
    "foot": "ft",
    "feet": "ft",
    "yard": "yd",
    "yards": "yd",
    "mile": "mi",
    "miles": "mi"
}

# Metres per unit, to compare one length written in two units ("1.5 km" and "1500 m").
METRES_PER_UNIT = {"mm": "0.001", "cm": "0.01", "m": "1", "km": "1000", "in": "0.0254", "ft": "0.3048",
                   "yd": "0.9144", "mi": "1609.344"}

NUMBER = re.compile(r'\d+(?:[.,]\d+)*')

def write_output(generated_combs, output_file):
    """
    Write a list of generated combination objects to a JSONL file.

    Args:
        generated_combs (list): List of objects with `.model_dump(mode="json")` method.
        output_file (str): Path to the output JSONL file.
    """
    os.makedirs(os.path.dirname(output_file), exist_ok=True)

    with open(output_file, "w") as out_file:
        for generated_comb in generated_combs:
            json.dump(generated_comb.model_dump(mode="json"), out_file)
            out_file.write('\n')

def find_pairs_fuzzy(list1, list2, threshold=80):
    """
    Find best fuzzy matches between two lists of strings using RapidFuzz.

    Args:
        list1 (list of str): First list of strings (e.g., ground truth).
        list2 (list of str): Second list of strings (e.g., predictions).
        threshold (int): Minimum match score (0–100) to consider as a match.

    Returns:
        tuple:
            paired (list of tuples): Matched pairs from list1 and list2.
            unpaired (dict): Unmatched items from both lists.
    """
    paired = []
    unpaired = {"list1": [], "list2": list2.copy()}

    for item in list1:
        match, score, idx = process.extractOne(item, list2, scorer=fuzz.ratio)
        if score >= threshold:
            paired.append((item, match))
            unpaired["list2"].remove(match)
        else:
            unpaired["list1"].append(item)

    return paired, unpaired

np.random.seed(0)
random.seed(0)
torch.manual_seed(0)
if torch.cuda.is_available():
    torch.cuda.manual_seed_all(0)
def find_pairs_semantic(reference_list, prediction_list, threshold=0.7):
    """
    Find best semantic matches between two lists using SentenceTransformer embeddings.

    Args:
        reference_list (list of str): List of reference strings.
        prediction_list (list of str): List of predicted strings.
        threshold (float): Minimum cosine similarity score to consider a valid match.

    Returns:
        tuple:
            paired (list of tuples): Matched (reference, prediction) pairs.
            unpaired (dict): Items in reference and prediction lists not matched.
    """
    paired = []
    unpaired = {"reference": reference_list.copy(), "prediction": prediction_list.copy()}

    # Compute embeddings
    embeddings1 = model.encode(reference_list, convert_to_numpy=True)
    embeddings2 = model.encode(prediction_list, convert_to_numpy=True)

    # Compute cosine similarity matrix
    similarity_matrix = cosine_similarity(embeddings1, embeddings2)
    matched_predictions = set()

    # Find best matches
    for i, row in enumerate(similarity_matrix):
        # Set similarity to -1 for already matched predictions
        for j in matched_predictions:
            row[j] = -1
        best_match_idx = np.argmax(row)  # Get index of highest similarity
        best_score = row[best_match_idx]  # Get the highest similarity score

        if best_score >= threshold:
            matched_item_pred = prediction_list[best_match_idx]
            matched_item_ref = reference_list[i]
            paired.append((reference_list[i], matched_item_pred))
            matched_predictions.add(best_match_idx)
            if matched_item_pred in unpaired['prediction']:
                unpaired["prediction"].remove(matched_item_pred)  # Remove matched item from unpaired list
            if matched_item_ref in unpaired['reference']:
                unpaired['reference'].remove(matched_item_ref)
        else:
            if reference_list[i] not in unpaired['reference']:
                unpaired["reference"].append(reference_list[i])
    return paired, unpaired

def load_key_table(path):
    """
    Load the key table (the tag list) where each row holds a "|"-separated bundle of descriptors.
    Maps each descriptor to its full bundle.

    Args:
        path (str): Path to the tag list: the one list is the tag search repository's
            `datasets/SPOT_OSM-tag-bundles.csv` (UTF-8, ","); an older Excel key table (.xlsx) reads too.

    Returns:
        dict: Mapping from descriptor to full list of related descriptors (bundle).
    """
    if str(path).lower().endswith('.csv'):
        primary_key_table = pd.read_csv(path, dtype=str, keep_default_na=False, encoding='utf-8')
    else:
        primary_key_table = pd.read_excel(path, engine='openpyxl')

    descriptors = {}
    for row in primary_key_table.to_dict(orient='records'):
        descriptors_str = row['descriptors']

        # The sheet's order, deduplicated: the first descriptor is the bundle's canonical name.
        # (A set made it depend on Python's hash seed, so it changed from run to run.)
        descriptors_lst = list(dict.fromkeys(
            d.strip().lower() for d in str(descriptors_str).split('|') if d.strip()))

        for desc in descriptors_lst:
            descriptors[desc] = descriptors_lst
    return descriptors

def normalize(obj):
    """
    Normalize nested dictionaries or lists to enable accurate comparison.
    - Lowercases strings
    - Converts some keys/values to a consistent format
    - Converts height values with units to "<value> <unit>" format

    Args:
        obj (dict | list | str): The object to normalize.

    Returns:
        Normalized version of the input object.
    """
    if isinstance(obj, dict):
        if 'name' in obj:
            obj['name'] = obj['name'].lower()
        # A cluster without one of the two (the model may leave maxDistance out) no longer stops
        # the run with a KeyError: what is there is compared, a missing key differs from a given one.
        for camel, lower in (('minPoints', 'minpoints'), ('maxDistance', 'maxdistance')):
            if camel in obj:
                obj[lower] = obj.pop(camel)
            if lower in obj:
                obj[lower] = str(obj[lower])
        if 'value' in obj:
            if isinstance(obj['value'], int):
                obj['value'] = str(obj['value'])
            obj['value']= obj['value'].lower()
        if obj['name'] == 'height':
            dist, metric = compose_metric(obj['value'])
            if dist:
                obj['value'] = f'{dist} {metric}'
        return {k: normalize(v) for k, v in sorted(obj.items()) if k != "id" and k!="name"}  # Exclude 'id' key
    elif isinstance(obj, list):
        return sorted((normalize(item) for item in obj), key=lambda x: repr(x))
    return obj

def are_dicts_equal(dict1, dict2):
    """
    Compare two dictionaries after normalization to check if they are equivalent.

    Args:
        dict1 (dict): First dictionary.
        dict2 (dict): Second dictionary.

    Returns:
        bool: True if normalized dictionaries are equal, else False.
    """
    normalized_dict_1 = normalize(dict1)
    normalized_dict_2 = normalize(dict2)

    print('normalized dict 1')
    print(normalized_dict_1)

    print('normalized dict 2')
    print(normalized_dict_2)

    return normalized_dict_1 == normalized_dict_2

def read_number(text):
    """A number as the query API and the NLP read it: a comma before exactly three digits
    separates thousands ("1,100" is 1100), another comma is a decimal point ("2,5" is 2.5), a
    single "." is a decimal point, several "." separate thousands. Returns a Decimal."""
    text = re.sub(r',(?=\d{3}(?!\d))', '', text).replace(',', '.')
    if text.count('.') > 1:
        text = text.replace('.', '')
    return Decimal(text)


def compose_metric(height):
    """
    Extract the number and the normalized unit from a length such as "200 meters", "5ft" or
    "12.4 yd".

    Args:
        height (str): A length as written.

    Returns:
        tuple:
            dist (str | None): The number, decimals kept, without trailing zeros ("50.50" → "50.5",
                "1,100" → "1100").
            metric (str | None): Standardized unit (e.g., "m", "ft"), lowercase.
    """
    match = NUMBER.search(str(height))
    if not match:
        return None, None
    dist = format(read_number(match.group()).normalize(), 'f')
    height = str(height)
    metric = (height[:match.start()] + height[match.end():]).replace(' ', '')
    metric = metric.replace('.', '').replace(',', '').lower()
    metric = DIST_LOOKUP.get(metric, metric)
    return dist, metric


def metres(length):
    """A length in metres (a Decimal), or None when it has no number or an unknown unit."""
    if length is None:
        return None
    dist, metric = compose_metric(length)
    if dist is None or metric not in METRES_PER_UNIT:
        return None
    return (Decimal(dist) * Decimal(METRES_PER_UNIT[metric])).quantize(Decimal('0.001'))
