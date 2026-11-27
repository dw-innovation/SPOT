"""The official benchmark's scores per part of the gold set, as JSON (for `./bench`).

    python -m benchmarking.report run1_eval.xlsx run2_eval.xlsx run3_eval.xlsx [--failures dev]

`evaluate_results` writes one row per gold sentence with its counts. This adds them up again for
two fixed parts of the gold set (dev and held-out) and for all of it, per run, and gives the mean
over the runs with the lowest and highest run. The parts follow `is_holdout`: every third
sentence by the hash of its text, so a sentence keeps its part when the sheet is reordered or
extended. The rules are those of Spot-Chatbot's `benchmark_report.py` (the chat repository),
copied here when the benchmark moved into its own repository: a change goes to both.

Prompt work reads the failures of the dev part only; the held-out part is for the scores.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math

import pandas as pd

HOLDOUT_SHARE = 3     # every third sentence, by hash

# (label, columns with the correct count(s), column with the total), as in evaluate_results.py.
# The group names the part of a query the ratio is about (the official benchmark's own breakdown).
RATIOS = [
    ("areas", "area", ("num_correct_name_area", "num_correct_bbox"), "total_area"),
    ("entities", "entity perfect match", ("num_entity_match_perfect",), "total_ref_entities"),
    ("entities", "entity type", ("num_correct_entity_type",), "total_ref_entities"),
    ("entities", "cluster distance", ("num_correct_cluster_distance",), "total_clusters"),
    ("entities", "cluster points", ("num_correct_cluster_points",), "total_clusters"),
    ("properties", "properties", ("num_correct_properties_perfect",), "total_properties"),
    ("properties", "height property", ("num_correct_height",), "total_height_property"),
    ("properties", "cuisine property", ("num_correct_cuisine_properties",), "total_cuisine_property"),
    ("properties", "colour property", ("num_correct_color",), "total_color_property"),
    ("relations", "relation precision", ("num_correct_rel_type",), "total_gen_rels"),
    ("relations", "distance relations", ("num_correct_dist_rels",), "total_dist_rels"),
    ("relations", "contains relations", ("num_correct_contains_rels",), "total_contains_rels"),
    ("spatial terms", "relative spatial terms", ("num_correct_relative_spatial_terms",),
     "total_relative_spatial_terms"),
]
COUNTS = [("entities", "num_missing_entity"), ("entities", "num_hallucinated_entity"),
          ("properties", "num_missing_properties"), ("properties", "num_hallucinated_properties"),
          ("relations", "num_hallucinated_rels")]
META = ["1 entity", "2 entities", "3 entities", "distance relation", "area", "proporties",
        "typos", "grammar mistakes", "rel spatial term", "cluster", "contains relation",
        "brand/name as property", "brand/name standalone", "non-roman alphabet"]
PARTS = ("dev", "holdout", "all")


def is_holdout(sentence: str) -> bool:
    """Whether a gold sentence belongs to the held-out part (about a third of them)."""
    digest = hashlib.sha1(" ".join(str(sentence).lower().split()).encode("utf-8")).hexdigest()
    return int(digest, 16) % HOLDOUT_SHARE == 0


def load(path: str) -> pd.DataFrame:
    rows = pd.read_excel(path, index_col=0)
    rows["holdout"] = rows["sentence"].map(is_holdout)
    return rows


def part_of(rows: pd.DataFrame, part: str) -> pd.DataFrame:
    return rows if part == "all" else rows[rows["holdout"] == (part == "holdout")]


def scores(rows: pd.DataFrame) -> dict:
    """{label: {"group", "value"}} for these rows; ratios in percent, counts per run as they are."""
    result = {"sentences": {"group": "all", "value": float(len(rows))},
              "perfect match": {"group": "all", "value": 100 * float(rows["is_perfect_match"].mean())}}
    for group, label, correct, total in RATIOS:
        if total in rows and rows[total].sum():
            value = 100 * sum(rows[c].sum() for c in correct if c in rows) / rows[total].sum()
            result[label] = {"group": group, "value": float(value)}
    for group, column in COUNTS:
        if column in rows:
            result[column.replace("num_", "").replace("_", " ")] = {"group": group,
                                                                     "value": float(rows[column].sum())}
    for field in META:
        tagged = rows[rows[field] == 1] if field in rows else rows.iloc[:0]
        if len(tagged):
            result[f"perfect match: {field}"] = {"group": "kind of sentence",
                                                 "value": 100 * float(tagged["is_perfect_match"].mean())}
    return result


def summarise(paths: list[str]) -> dict:
    """Per part and label: the mean over the runs, the lowest and the highest run."""
    runs = [load(path) for path in paths]
    out = {"runs": len(runs), "files": list(paths), "parts": {}}
    for part in PARTS:
        per_run = [scores(part_of(rows, part)) for rows in runs]
        labels = list(dict.fromkeys(label for run in per_run for label in run))
        table = {}
        for label in labels:
            values = [run[label]["value"] for run in per_run if label in run]
            values = [v for v in values if not math.isnan(v)]
            if not values:
                continue
            group = next(run[label]["group"] for run in per_run if label in run)
            table[label] = {"group": group, "mean": sum(values) / len(values),
                            "min": min(values), "max": max(values)}
        out["parts"][part] = table
    return out


def failures(path: str, part: str) -> list[dict]:
    """The sentences of one part without a perfect match in one run, with gold and prediction."""
    rows = part_of(load(path), part)
    failed = rows[~rows["is_perfect_match"].astype(bool)]
    return [{"sentence": str(row["sentence"]), "gold": str(row["yaml_true_string"]).strip(),
             "prediction": str(row["yaml_pred_string"]).strip()} for _, row in failed.iterrows()]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("runs", nargs="+", help="per-sentence result files of evaluate_results (_eval.xlsx)")
    parser.add_argument("--failures", choices=PARTS, help="also list the sentences of this part that failed in the first run")
    args = parser.parse_args()
    out = summarise(args.runs)
    if args.failures:
        out["failures"] = {"part": args.failures, "rows": failures(args.runs[0], args.failures)}
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
