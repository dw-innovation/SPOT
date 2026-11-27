"""Case sets: one JSON object per line in e2e/cases/<set>.jsonl.

    {"id": "s01", "sentence": "pharmacies in Skopje"}                  # both paths
    {"id": "d01", "turns": ["bars in Bonn", "only those near a river"]}  # a dialogue, chat path only
    {"id": "s02", "sentence": "...", "paths": ["chat"], "bbox": [...], "areas": ["Bonn"], ...}

`areas` lists area names to record in the geocode cache ahead of a run; any other field (gold
IMR, gold ids, category) is kept in the case's `info` for the scorer.
"""

from __future__ import annotations

import json
from pathlib import Path

from .config import E2E_DIR
from .runner import Case

CASES_DIR = E2E_DIR / "cases"


def set_path(name: str) -> Path:
    return CASES_DIR / f"{name}.jsonl"


def available_sets() -> list[str]:
    return sorted(p.stem for p in CASES_DIR.glob("*.jsonl"))


def load_cases(path: Path) -> list[Case]:
    cases, seen = [], set()
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("//"):
            continue
        try:
            case = Case.from_dict(json.loads(line))
        except (ValueError, KeyError, TypeError) as error:
            raise ValueError(f"{path}:{number}: {error}") from error
        if case.id in seen:
            raise ValueError(f"{path}:{number}: duplicate case id {case.id}")
        seen.add(case.id)
        cases.append(case)
    return cases


def area_names(cases: list[Case]) -> list[str]:
    """Names to record before a run: the cases' `areas`, and the gold IMR's area if there is one."""
    names = []
    for case in cases:
        names += case.info.get("areas") or []
        gold_area = ((case.info.get("gold") or {}).get("imr") or {}).get("area") or {}
        if gold_area.get("type") == "area" and gold_area.get("value"):
            names.append(gold_area["value"])
    return list(dict.fromkeys(names))
